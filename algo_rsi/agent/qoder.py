"""One stateless Qoder CLI turn with the same I/O and receipt limits as Codex."""

import json
import os
import re
import signal
import stat
import subprocess
import tempfile
import time
from collections.abc import Callable
from contextlib import suppress
from dataclasses import dataclass, field
from hashlib import sha256
from pathlib import Path

from algo_rsi.rules import RuleError

from .codex import _consume, _failure, normalize_usage
from .protocol import _unique

MODEL_PATTERN = r"[A-Za-z0-9][A-Za-z0-9_.-]{0,63}"


def _valid_model(name):
    return isinstance(name, str) and re.fullmatch(MODEL_PATTERN, name)


@dataclass
class _Output:
    output_limit: int
    data: bytearray = field(default_factory=bytearray)

    def accept(self, line: bytes):
        self.data.extend(line)
        self.data.append(10)


def _attach_login(config):
    """Handle the CN CLI's separate login directory without loading user settings."""
    root = Path(os.environ.get("QODER_CONFIG_DIR", Path.home() / ".qoder"))
    if not root.is_absolute() or not (root / ".auth").is_dir():
        return
    auth = root.resolve(strict=True) / ".auth"
    info = auth.lstat()
    if (
        not stat.S_ISDIR(info.st_mode)
        or info.st_uid != os.getuid()
        or info.st_mode & 0o077
    ):
        raise RuleError("auth")
    for parent in auth.parents:
        info = parent.stat()
        # Sticky system temp directories protect user-owned children.
        if info.st_uid not in (0, os.getuid()) or (
            info.st_mode & 0o022 and not info.st_mode & stat.S_ISVTX
        ):
            raise RuleError("auth")
    (config / ".auth").symlink_to(auth, target_is_directory=True)


def _run(executable, args, payload, deadline, limit):
    # Keep user skills, hooks, memories, projects and custom providers out.
    with (
        tempfile.TemporaryDirectory(dir="/tmp", prefix="rsi-qoder-") as home,
        tempfile.TemporaryFile(dir="/tmp") as stdin,
    ):
        cwd = Path(home) / "work"
        cwd.mkdir()
        env = {
            k: os.environ[k]
            for k in (
                "PATH",
                "QODER_PERSONAL_ACCESS_TOKEN",
                "QODER_SERVICE_ACCOUNT_KEY",
            )
            if k in os.environ
        }
        config = Path(home) / "config"
        config.mkdir(mode=0o700)
        if not (
            env.get("QODER_PERSONAL_ACCESS_TOKEN")
            or env.get("QODER_SERVICE_ACCOUNT_KEY")
        ):
            _attach_login(config)
        env["HOME"] = home
        command = [
            executable,
            "--config-dir",
            str(config),
            "--setting-sources",
            "",
            "--strict-mcp-config",
            "--mcp-config",
            '{"mcpServers":{}}',
            "--max-model-request-retries",
            "0",
            "--tools",
            "",
            "-o",
            "json" if "--list-models" in args else "stream-json",
            *args,
        ]
        stdin.write(payload)
        stdin.seek(0)
        output = _Output(limit)
        if time.monotonic() >= deadline:
            raise RuleError("timeout")
        with subprocess.Popen(
            command,
            cwd=cwd,
            env=env,
            stdin=stdin,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            start_new_session=True,
        ) as proc:
            try:
                _consume(proc, deadline, output)
            finally:
                # A launcher can exit before its children close or terminate.
                with suppress(ProcessLookupError):
                    os.killpg(proc.pid, signal.SIGKILL)
        return output.data.decode().strip()


def list_models(executable: str) -> list[str]:
    """Read only explicit model IDs. A zero exit with no models is possible."""
    try:
        raw = _run(
            executable, ["--list-models"], b"", time.monotonic() + 10, 128 * 1024
        )
        if not raw:
            return []
        # CN 1.1.104 prints this exact one-column header even with -o json.
        lines = raw.splitlines()
        if lines[0] == "MODEL":
            values = lines[1:]
        else:
            values = json.loads(raw, object_pairs_hook=_unique)
        if isinstance(values, dict):
            if values.get("error") or values.get("is_error") or values.get("errors"):
                raise ValueError
            values = values.get("models")
        if not isinstance(values, list):
            raise TypeError
        names = []
        for item in values:
            if isinstance(item, dict):
                if item.get("available", True) is not True or item.get("disabled"):
                    continue
                item = item.get("id")
            if not _valid_model(item) or item.lower() in {
                "null",
                "true",
                "false",
                "error",
                "warning",
            }:
                raise ValueError
            names.append(item)
        return list(dict.fromkeys(names))
    except (
        OSError,
        subprocess.TimeoutExpired,
        ValueError,
        TypeError,
        RecursionError,
    ) as exc:
        if isinstance(exc, RuleError) and str(exc) == "auth":
            raise ValueError(
                "Qoder 隔离进程认证失败，请检查工作台环境的 QODER_CONFIG_DIR 登录目录或环境认证"
            ) from None
        raise ValueError(
            "无法从 Qoder CLI 读取模型目录，请核对隔离环境认证与 --list-models 输出"
        ) from None


def _usage(data):
    if isinstance(data, dict):
        data = data.copy()
        for old, new in (
            ("cache_read_input_tokens", "cached_input_tokens"),
            ("cache_creation_input_tokens", "cache_write_input_tokens"),
        ):
            if old in data:
                if new in data and data[new] != data[old]:
                    raise RuleError("invalid_events")
                data[new] = data.pop(old)
    return normalize_usage(data) or None


def _result(raw, receipt):
    """Validate the final SDK result envelope before decoding its nested response."""
    frames = [
        json.loads(line, object_pairs_hook=_unique)
        for line in raw.strip("\r\n").split("\n")
    ]
    if not frames or not all(isinstance(f, dict) for f in frames):
        raise RuleError("invalid_events")
    event = frames.pop()
    configured = None
    reported = set()
    for item in frames:
        if item.get("type") == "system":
            if item.get("model") is not None:
                if item["model"] != receipt["requested_model"]:
                    raise RuleError("cli_error")
                if item.get("subtype") == "init":
                    configured = item["model"]
        elif item.get("type") == "assistant":
            message = item.get("message")
            if not isinstance(message, dict):
                raise RuleError("invalid_events")
            if message.get("model") is not None:
                if not _valid_model(message["model"]):
                    raise RuleError("invalid_events")
                reported.add(message["model"])
            if not isinstance(message.get("content"), list):
                raise RuleError("invalid_events")
            for block in message["content"]:
                if not isinstance(block, dict) or block.get("type") not in (
                    "text",
                    "thinking",
                ):
                    raise RuleError("tool_use")
        else:
            raise RuleError("invalid_events")

    if not isinstance(event, dict) or event.get("type") != "result":
        raise RuleError("invalid_events")
    if (
        event.get("is_error") is True
        or event.get("errors")
        or event.get("error_code")
        or str(event.get("subtype")).startswith("error")
    ):
        raise RuleError(
            _failure(str(event.get("errors") or event.get("error_code", "")))
        )
    if (
        event.get("subtype") != "success"
        or event.get("is_error") is not False
        or type(event.get("num_turns")) is not int
        or event["num_turns"] != 1
        or not isinstance(event.get("result"), str)
        or not event["result"].strip()
    ):
        raise RuleError("invalid_events")
    if any(
        event.get(key)
        for key in (
            "permission_denials",
            "tool_calls",
            "tool_use",
            "tool_results",
            "origin",
        )
    ):
        raise RuleError("tool_use")
    usage = event.get("usage")
    if isinstance(usage, dict):
        server_tools = usage.get("server_tool_use", {})
        if not isinstance(server_tools, dict) or any(server_tools.values()):
            raise RuleError("tool_use")
    by_model = event.get("modelUsage", event.get("model_usage", {}))
    if event.get("model_usage", by_model) != by_model:
        raise RuleError("invalid_events")
    if not isinstance(by_model, dict) or len(by_model) > 1:
        raise RuleError("invalid_events")
    model = event.get("model")
    if by_model:
        name, stats = next(iter(by_model.items()))
        if not isinstance(stats, dict) or model not in (None, name):
            raise RuleError("invalid_events")
        if any(
            stats.get(key)
            for key in (
                "webSearchRequests",
                "web_search_requests",
                "webFetchRequests",
                "web_fetch_requests",
            )
        ):
            raise RuleError("tool_use")
        model = name
    if reported and reported != {model}:
        raise RuleError("invalid_events")
    # The CN CLI can confirm the selection but only return a generic
    # accounting key. Never turn that key into an asserted model identity.
    if (
        configured
        and model == "dfmodel"
        and reported == {"dfmodel"}
        and not event.get("model")
    ):
        receipt["cli_selection"] = configured
        receipt["usage_key"] = model
        model = None
    receipt["usage"] = _usage(event.get("usage"))
    if model is not None:
        if not _valid_model(model):
            raise RuleError("invalid_events")
        receipt["model"] = model
        if model != receipt["requested_model"]:
            raise RuleError("cli_error")
    return event["result"]


@dataclass(frozen=True)
class QoderAgent:
    model: str
    executable: str = "qodercli"
    timeout: float = 90
    output_limit: int = 256 * 1024

    def __post_init__(self):
        if not _valid_model(self.model):
            raise ValueError("invalid_model")
        if type(self.timeout) not in (int, float) or not 0 < self.timeout <= 90:
            raise ValueError("invalid_timeout")
        if (
            type(self.output_limit) is not int
            or not 0 < self.output_limit <= 768 * 1024
        ):
            raise ValueError("invalid_output_limit")

    def request(self, prompt: str, decode: Callable[[str], dict]) -> dict:
        started = time.monotonic()
        payload = prompt.encode()
        receipt = {
            "provider": "qoder",
            "prompt": prompt,
            "prompt_sha256": sha256(payload).hexdigest(),
            "requested_model": self.model,
            "model": None,
            "usage": None,
            "response": None,
            "response_text": None,
        }
        phase = "cli"
        try:
            raw = _run(
                self.executable,
                [
                    "-p",
                    "--no-session-persistence",
                    "--max-turns",
                    "1",
                    "-m",
                    self.model,
                    # Bound long agent-style reasoning for this CLI model only.
                    *(
                        ["--thinking", "disabled"]
                        if self.model == "DeepSeek-Flash"
                        else []
                    ),
                ],
                payload,
                started + self.timeout,
                self.output_limit,
            )
            phase = "result"
            text = _result(raw, receipt)
            phase = "decode"
            response = decode(text)
            if not isinstance(response, dict):
                raise RuleError("invalid_response")
            receipt.update(status="ok", response=response, response_text=text)
        except OSError:
            receipt["status"] = "unavailable"
        except subprocess.TimeoutExpired:
            receipt["status"] = "timeout"
        except RuleError as error:
            receipt["status"] = str(error)
        except (ValueError, RecursionError):
            receipt["status"] = (
                "invalid_response" if phase == "decode" else "invalid_events"
            )
        if receipt["status"] != "ok":
            event = (
                "result/model_mismatch"
                if receipt["model"] not in (None, self.model)
                else phase
            )
            receipt["diagnostic"] = {
                "phase": phase,
                "event": event,
                "line": int(phase != "cli"),
            }
        receipt["elapsed_ms"] = round((time.monotonic() - started) * 1000)
        return receipt
