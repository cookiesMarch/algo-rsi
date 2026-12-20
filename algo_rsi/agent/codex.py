"""One bounded, read-only Codex CLI proposal on macOS/Linux."""

import hashlib
import json
import os
import re
import selectors
import signal
import subprocess
import tempfile
import time
from collections.abc import Callable, Iterable
from contextlib import suppress
from dataclasses import dataclass

from algo_rsi import cancellation
from algo_rsi.problems import DEFAULT
from algo_rsi.rules import RuleError

from .protocol import _unique, build_prompt, decode_proposal

_DISABLED_FEATURES = (
    "shell_tool",
    "shell_snapshot",
    "view_image",
    "image_generation",
    "browser_use",
    "browser_use_external",
    "browser_use_full_cdp_access",
    "browser_annotation_api",
    "computer_use",
    "in_app_browser",
    "in_app_local_automation",
    "code_mode_host",
    "apps",
    "hooks",
    "multi_agent",
    "multi_agent_v2",
    "remote_plugin",
    "plugins",
    "plugin_sharing",
    "memories",
    "external_agent_memory_import",
    "mcp_connection_sharing",
    "mcp_shared_repl_cwd",
    "goals",
    "sleep_tool",
    "tool_suggest",
    "skill_mcp_dependency_install",
    "unbounded_connection_retries",
)

_CONFIG = (
    'forced_login_method="chatgpt"',
    'approval_policy="never"',
    'web_search="disabled"',
    *(f"features.{feature}=false" for feature in _DISABLED_FEATURES),
    "features.skip_host_skill_discovery=true",
    "features.code_mode.enabled=false",
    "plugins._default.enabled=false",
    "skills.include_instructions=false",
    "skills.bundled.enabled=false",
    "project_doc_max_bytes=0",
    "mcp_servers={}",
)


@dataclass(frozen=True)
class CodexAgent:
    executable: str = "codex"
    model: str | None = None
    timeout: float = 90
    output_limit: int = 256 * 1024

    def __post_init__(self) -> None:
        if (
            type(self.output_limit) is not int
            or not 0 < self.output_limit <= 768 * 1024
        ):
            raise ValueError("invalid_output_limit")
        if type(self.timeout) not in (int, float) or not 0 < self.timeout <= 90:
            raise ValueError("invalid_timeout")
        if self.model is not None and not re.fullmatch(
            r"[a-z0-9][a-z0-9.-]{0,63}", self.model
        ):
            raise ValueError("invalid_model")

    def _command(self) -> list[str]:
        argv = [
            self.executable,
            "exec",
            "--ephemeral",
            "--json",
            "--skip-git-repo-check",
            "--sandbox",
            "read-only",
            "--ignore-user-config",
            "--no-subagents",
        ]
        if self.model:
            argv.extend(["--model", self.model])
        for config in _CONFIG:
            argv.extend(["-c", config])
        # This CLI rejects these two feature names as legacy -c overrides.
        return [*argv, "--disable", "pets", "--disable", "pets_creation", "-"]

    def propose(self, *, seen: Iterable[object] = (), **request) -> dict:
        prompt = build_prompt(**request)
        prior = [row["rule"] for row in request["feedback"] if "rule" in row]
        excluded = [request["parent_rule"], *prior, *seen]
        return self.request(
            prompt,
            lambda text: decode_proposal(
                text, scenario=request.get("scenario", DEFAULT), seen=excluded
            ),
        )

    def request(self, prompt: str, decode: Callable[[str], dict]) -> dict:
        """Run one bounded turn and retain only a protocol-validated response."""
        payload = prompt.encode()
        started = time.monotonic()
        receipt = {
            "prompt": prompt,
            "prompt_sha256": hashlib.sha256(payload).hexdigest(),
            "requested_model": self.model,
            "model": None,
            "usage": None,
            "response": None,
            "response_text": None,
        }
        stream = _Events(requested_model=self.model, output_limit=self.output_limit)
        try:
            _run(self._command(), payload, started + self.timeout, stream)
            if stream.phase != "done":
                raise RuleError("invalid_events")
            response = decode(stream.text)
            receipt.update(status="ok", response=response, response_text=stream.text)
        except OSError:
            receipt["status"] = "unavailable"
        except subprocess.TimeoutExpired:
            receipt["status"] = "timeout"
        except RuleError as error:
            receipt["status"] = str(error)
        if receipt["status"] != "ok":
            receipt["diagnostic"] = {
                "phase": stream.phase,
                "event": stream.last_event,
                "line": stream.line_number,
            }
        receipt.update(usage=stream.usage, model=stream.model)
        receipt["elapsed_ms"] = round(1000 * (time.monotonic() - started))
        return receipt


def _failure(message: str) -> str:
    if re.search(r"(?i)quota|usage[_ ]limit|rate[_ ]limit|\b429\b|额度", message):
        return "quota"
    if re.search(r"(?i)auth|log(?:ged)?[ -]?in|sign in|\b401\b|\b403\b|登录", message):
        return "auth"
    return "cli_error"


# codex exec 0.179.0 reports our two tool restrictions as error items before
# turn.started. Keep the restrictions and reject all other warning text.
_HOST_DISABLED = (
    "Code Mode is unavailable because code-mode host is disabled. "
    "Code mode will fail closed; enable `features.code_mode_host` "
    "and install `codex-code-mode-host`."
)
_SKIP_DISCOVERY = re.compile(
    r"Under-development features enabled: skip_host_skill_discovery\. "
    r"Under-development features are incomplete and may behave unpredictably\. "
    r"To suppress this warning, set `suppress_unstable_features_warning = true` "
    r"in /[^\r\n]+/config\.toml\."
)


def _startup_warning(item: dict) -> bool:
    message = item.get("message")
    return (
        item.keys() - {"model"} == {"id", "type", "message", "severity"}
        and item["severity"] == "warning"
        and isinstance(item["id"], str)
        and re.fullmatch(r"item_[0-9]+", item["id"]) is not None
        and isinstance(message, str)
        and (
            message == _HOST_DISABLED or _SKIP_DISCOVERY.fullmatch(message) is not None
        )
    )


_TURN_EVENTS = (
    "error",
    "turn.failed",
    "thread.started",
    "turn.started",
    "turn.completed",
)
_TOOL_ITEMS = (
    "tool_call",
    "command_execution",
    "file_change",
    "mcp_tool_call",
    "web_search",
    "function_call_output",
    "hook_prompt",
    "sub_agent_activity",
    "collab_tool_call",
    "todo_list",
    "image_generation",
)


@dataclass
class _Events:
    """Accept a single complete turn. Unknown item types could involve tools."""

    requested_model: str | None
    output_limit: int = 256 * 1024
    phase: str = "thread"
    last_event: str = "none"
    line_number: int = 0
    text: str | None = None
    commentary: bool = False
    usage: dict | None = None
    model: str | None = None

    def accept(self, line: bytes) -> None:
        self.line_number += 1
        self.last_event = "malformed"
        try:
            event = json.loads(line.decode(), object_pairs_hook=_unique)
        except (ValueError, RecursionError):
            raise RuleError("invalid_events") from None
        if not isinstance(event, dict):
            raise RuleError("invalid_events")
        kind = event.get("type")
        item_event = kind in ("item.started", "item.updated", "item.completed")
        self.last_event = kind if item_event or kind in _TURN_EVENTS else "unknown"
        self._check_model(event.get("model"))
        if item_event:
            self._item(kind, event.get("item"))
            return
        if kind in ("error", "turn.failed"):
            raise RuleError(_failure(line.decode()))
        if self.phase == "thread" and kind == "thread.started":
            if not isinstance(event.get("thread_id"), str) or not event["thread_id"]:
                raise RuleError("invalid_events")
            self.phase = "turn"
        elif self.phase == "turn" and kind == "turn.started":
            self.phase = "items"
        elif (
            self.phase == "items" and kind == "turn.completed" and self.text is not None
        ):
            self.usage = normalize_usage(event.get("usage"))
            self.phase = "done"
        else:
            raise RuleError("invalid_events")

    def _check_model(self, model: object) -> None:
        if model is None:
            return
        expected = self.requested_model or self.model
        if isinstance(model, str) and re.fullmatch(r"gpt-[a-z0-9.-]{1,40}", model):
            self.model = model
        if expected is not None and model != expected:
            self.last_event += "/model_mismatch"
            raise RuleError("cli_error")

    def _item(self, event_type: str, item: object) -> None:
        if not isinstance(item, dict):
            raise RuleError("invalid_events")
        self._check_model(item.get("model"))
        kind = item.get("type")
        if kind == "error":
            self.last_event += "/error"
            if item.get("severity") == "warning":
                self.last_event += "/warning"
            if (
                self.phase in ("thread", "turn")
                and event_type == "item.completed"
                and _startup_warning(item)
            ):
                return
            raise RuleError(_failure(str(item.get("message", ""))))
        if kind not in ("reasoning", "agent_message"):
            self.last_event += "/" + (kind if kind in _TOOL_ITEMS else "unknown")
            raise RuleError("tool_use")
        self.last_event += "/" + kind
        if (
            self.phase != "items"
            or event_type != "item.completed"
            or not isinstance(item.get("text"), str)
        ):
            raise RuleError("invalid_events")
        if kind == "reasoning":
            return
        if self.text is not None:
            raise RuleError("invalid_events")
        if item.get("phase") == "commentary":
            self.commentary = True
            return
        # A single unphased message is valid on older CLI versions.
        if (self.commentary or "phase" in item) and item.get("phase") != "final_answer":
            raise RuleError("invalid_events")
        self.text = item["text"]


def normalize_usage(data: object) -> dict | None:
    if data is None:
        return None
    if not isinstance(data, dict):
        raise RuleError("invalid_events")
    allowed = (
        "input_tokens",
        "cached_input_tokens",
        "cache_write_input_tokens",
        "output_tokens",
        "reasoning_output_tokens",
    )
    values = {key: data[key] for key in allowed if key in data}
    if any(type(value) is not int or value < 0 for value in values.values()):
        raise RuleError("invalid_events")
    return values


def _run(argv: list[str], payload: bytes, deadline: float, stream: _Events) -> None:
    env = {k: os.environ[k] for k in ("HOME", "CODEX_HOME", "PATH") if k in os.environ}
    with (
        tempfile.TemporaryDirectory(dir="/tmp", prefix="rsi-propose-") as cwd,
        tempfile.TemporaryFile(dir="/tmp") as stdin,
    ):
        stdin.write(payload)
        stdin.seek(0)
        with subprocess.Popen(
            argv,
            cwd=cwd,
            env=env,
            stdin=stdin,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            start_new_session=True,
        ) as proc:
            try:
                _consume(proc, deadline, stream)
            finally:
                # The npm launcher can have a separate native CLI child.
                if proc.returncode is None:
                    with suppress(ProcessLookupError):
                        os.killpg(proc.pid, signal.SIGKILL)


def _consume(proc: subprocess.Popen, deadline: float, stream: _Events) -> None:
    pending = b""
    diagnostic = bytearray()
    remaining = stream.output_limit
    with selectors.DefaultSelector() as pipes:
        pipes.register(proc.stdout, selectors.EVENT_READ)
        pipes.register(proc.stderr, selectors.EVENT_READ)
        while pipes.get_map():
            budget = deadline - time.monotonic()
            cancellation.check()
            if budget <= 0:
                raise RuleError("timeout")
            for pipe, _ in pipes.select(min(budget, 0.1)):
                chunk = os.read(pipe.fd, 65536)
                if not chunk:
                    pipes.unregister(pipe.fd)
                    continue
                remaining -= len(chunk)
                if remaining < 0:
                    raise RuleError("output_limit")
                if pipe.fileobj is proc.stderr:
                    diagnostic.extend(chunk)
                    continue
                *lines, pending = (pending + chunk).split(b"\n")
                for line in lines:
                    stream.accept(line)
    while True:
        cancellation.check()
        remaining_time = deadline - time.monotonic()
        if remaining_time <= 0:
            raise RuleError("timeout")
        try:
            exit_code = proc.wait(timeout=min(0.1, remaining_time))
            break
        except subprocess.TimeoutExpired:
            continue
    failure = _failure(diagnostic.decode(errors="replace")) if exit_code else None
    if pending:
        try:
            stream.accept(pending)
        except RuleError as error:
            if str(error) == "invalid_events" and failure in ("quota", "auth"):
                raise RuleError(failure) from None
            raise
    if failure:
        raise RuleError(failure)
