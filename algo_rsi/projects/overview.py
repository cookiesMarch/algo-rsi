"""A separately authorized, one-shot technical report outside experiment journals."""

import fcntl
import hashlib
import hmac
import json
import logging
import os
import secrets
import subprocess
from contextlib import contextmanager
from stat import S_ISREG

from algo_rsi.agent import settings
from algo_rsi.agent.provider import check_model_text, codex, matches_model
from algo_rsi.experiment.records import digest, encode, now, save

from . import gh_e, history, technical

MODEL = "gpt-6.2-sol"
_TERMINAL = {"completed", "blocked", "stopped"}
_EVIDENCE_ERRORS = (
    OSError,
    ValueError,
    TypeError,
    KeyError,
    IndexError,
    RecursionError,
)


def supports(record):
    return (
        record.get("mode") in ("codex", "qoder")
        and record.get("status") in _TERMINAL
        and bool(record.get("completedAt"))
        and (record.get("study") or {}).get("algorithmMode") == "full"
    )


def _public(record, files):
    return (
        record["snapshot"] == gh_e.PROJECT_SHA
        and record["study"] == gh_e.spec(record.get("config", {}))
        and any(
            row.get("phase") == "finished" and row.get("requestedModel")
            for row in record["events"]
        )
        and gh_e.matches(files, record["config"])
    )


@contextmanager
def _lock(path, *, create=False):
    flags = os.O_NOFOLLOW | os.O_NONBLOCK | (os.O_CREAT if create else 0)
    with os.fdopen(os.open(path, os.O_RDONLY | flags, 0o600), "rb") as handle:
        if not S_ISREG(os.fstat(handle.fileno()).st_mode):
            raise OSError("overview lock is not a regular file")
        fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        yield


class Overview:
    def __init__(self, data, problem):
        self.root = data / "technical-overviews"
        self.problem = problem
        self._key = secrets.token_bytes(32)

    def _token(self, record, prompt, selected):
        request = encode(
            [record["id"], digest(record), selected.provider, selected.model, prompt]
        )
        return hmac.digest(self._key, request, "sha256").hex()

    def _read(self, key):
        path = self.root / f"{key}.json"
        try:
            if self.root.is_symlink():
                return {"status": "failed"}
            with os.fdopen(
                os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb"
            ) as source:
                info = os.fstat(source.fileno())
                if not S_ISREG(info.st_mode) or info.st_size > 512 * 1024:
                    return {"status": "failed"}
                state = json.load(source)
            if state.get("status") in {"pending", "ready", "failed"}:
                return state
        except FileNotFoundError:
            return {}
        except (*_EVIDENCE_ERRORS, AttributeError):
            pass
        return {"status": "failed"}

    def _state(self, key):
        state = self._read(key)
        if state.get("status") != "pending":
            return state
        try:
            with _lock(self.root / f"{key}.lock"):
                # If the owner released the lock, either its final receipt is
                # durable or the one-shot attempt ended without a receipt.
                latest = self._read(key)
                return (
                    latest
                    if latest.get("status") in {"ready", "failed"}
                    else {"status": "failed"}
                )
        except BlockingIOError:
            return state
        except OSError:
            return {"status": "failed"}

    @staticmethod
    def _view(state, facts, public, record):
        status = state.get("status", "local")
        if status == "ready":
            try:
                if not public or state.get("recordDigest") != digest(record):
                    raise ValueError("overview evidence changed")
                report = technical.decode(
                    json.dumps(state["report"], ensure_ascii=False), facts
                )
            except _EVIDENCE_ERRORS:
                status, report = "failed", technical.local(facts)
        else:
            report = technical.local(facts)
        return {
            "status": status,
            "report": report,
            "canGenerate": public and status == "local",
        } | (
            {
                "datasetRelation": "同族实例共用客户坐标和需求，复评考察同规模时间窗变化。"
            }
            if public
            else {}
        )

    def view(self, folder, record, files):
        try:
            if supports(record):
                facts = technical.build(folder, record)
                return self._view(
                    self._state(record["id"]), facts, _public(record, files), record
                )
        except _EVIDENCE_ERRORS:
            # An old/malformed technical trail must not break record playback.
            pass
        return None

    def action(self, path, body, folder, record):
        preview = path == "overview-preview"
        if preview and body.keys() != {"id"}:
            raise self.problem(400, "请指定要总结的实验")
        if not preview and (
            body.keys() != {"id", "token", "consent"}
            or body["consent"] is not True
            or not isinstance(body["token"], str)
            or len(body["token"]) != 64
            or not body["token"].isascii()
        ):
            raise self.problem(400, "请审阅并确认仅调用一次")
        if not supports(record) or not _public(
            record, history.snapshot(folder, record)
        ):
            raise self.problem(409, "仅支持已结束的登记公开算法实验")
        key = record["id"]
        facts = technical.build(folder, record)
        prompt = technical.prompt(facts)
        check_model_text([prompt])
        selected = settings.current()
        token = self._token(record, prompt, selected)
        if preview:
            if self._state(key):
                raise self.problem(409, "本实验的技术总结已发起")
            return {
                "prompt": prompt,
                "token": token,
                "model": selected.model,
                "provider": selected.provider,
            }
        if not hmac.compare_digest(token, body["token"]):
            raise self.problem(409, "发送内容已变化，请重新预览确认")
        return self._generate(key, prompt, facts, record, selected)

    def _generate(self, key, prompt, facts, record, selected):
        try:
            self.root.mkdir(mode=0o700, exist_ok=True)
            if self.root.is_symlink():
                raise OSError("overview storage is a symlink")
            # Persist the new sidecar directory before reserving the first call.
            fd = os.open(self.root.parent, os.O_RDONLY)
            try:
                os.fsync(fd)
            finally:
                os.close(fd)
            with _lock(self.root / f"{key}.lock", create=True):
                state = self._read(key)
                if state:
                    if state["status"] == "pending":
                        state = {"status": "failed"}
                    return self._view(state, facts, True, record)
                path = self.root / f"{key}.json"
                reservation = {
                    "status": "pending",
                    "reservedAt": now(),
                    "recordDigest": digest(record),
                    "prompt": prompt,
                    "promptSha256": hashlib.sha256(prompt.encode()).hexdigest(),
                    "requestedModel": selected.model,
                    "provider": selected.provider,
                }
                save(path, reservation)
                state = self._request(reservation, facts)
                save(path, state)
                return self._view(state, facts, True, record)
        except BlockingIOError:
            return self._view({"status": "pending"}, facts, True, record)
        except OSError:
            raise self.problem(503, "技术总结记录暂不可写") from None

    @staticmethod
    def _request(reservation, facts):
        prompt = reservation["prompt"]
        state = reservation | {"status": "failed"}
        try:
            receipt = settings.client(
                reservation["provider"], reservation["requestedModel"], codex=codex
            ).request(prompt, lambda text: technical.decode(text, facts))
            state["receipt"] = {
                key: receipt.get(key)
                for key in ("status", "model", "usage", "elapsed_ms", "prompt_sha256")
            }
            if (
                receipt.get("status") == "ok"
                and matches_model(
                    receipt,
                    reservation["requestedModel"],
                    strict=True,
                    provider=reservation["provider"],
                )
                and receipt.get("prompt") == prompt
                and receipt.get("prompt_sha256") == reservation["promptSha256"]
                and isinstance(receipt.get("response"), dict)
            ):
                state.update(status="ready", report=receipt["response"])
        except (
            *_EVIDENCE_ERRORS,
            AttributeError,
            RuntimeError,
            subprocess.SubprocessError,
        ):
            # The attempt already consumed its reservation even if the transport failed.
            logging.getLogger(__name__).warning("Technical overview provider failed")
        return state | {"finishedAt": now()}
