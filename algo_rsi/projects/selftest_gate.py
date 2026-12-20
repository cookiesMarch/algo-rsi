"""Persist local judge verification against a frozen experiment definition."""

import fcntl
import json
import os
import re
from collections import OrderedDict
from contextlib import contextmanager
from stat import S_ISREG
from uuid import uuid4

from algo_rsi.experiment.records import digest, save

from . import generated, scope, selftest

_SHA256 = re.compile(r"[0-9a-f]{64}")
_REVISION = re.compile(r"[0-9a-f]{32}")
_MESSAGES = {
    "untested": "尚未运行评测器自测",
    "required": "生成的评测器须通过正例和反例自测后才能启动",
    "running": "评测器自测尚未完成，请完成后重新预检",
    "stale": "实验定义或自测示例已变化，请重新运行自测",
    "error": "评测器自测执行失败，请修正后重新运行",
    "failed": "评测器自测结果与预期不符，请修正后重新运行",
    "incomplete": "请提供正例和反例并重新运行评测器自测",
    "passed": "评测器自测通过",
}


def _generated(files, config):
    return config.get("evaluator") == generated.ENTRY and generated.identified(files)


def _status(state, binding, examples_sha):
    status = state["status"]
    if status in ("error", "running"):
        return status
    if (
        state["binding"] != binding
        or (status == "passed" and examples_sha is None)
        or (examples_sha is not None and state["examples"] != examples_sha)
    ):
        return "stale"
    return status


def _view(status):
    return {
        "status": status,
        "blocked": status not in ("untested", "passed"),
        "message": _MESSAGES[status],
    }


class Gate:
    def __init__(self, data):
        self.root = data / "project-selftests"
        self._latest = OrderedDict()

    def _key(self, files, config, dedicated):
        # Replacing the judge must not clear verification for this solver.
        # Separate solvers may intentionally reuse the same judge.
        entry = config["entry"]
        family = "dedicated-solver" if dedicated else "solver"
        return digest([family, entry, files.get(entry.partition(":")[0])])

    def binding(self, snapshot, config):
        inputs = {key: value for key, value in config.items() if key != "title"}
        return digest(
            {
                "version": 2,
                "snapshot": snapshot,
                "config": {"searchGuards": {}} | inputs,
            }
        )

    def examples_sha(self, files, config, examples):
        if examples is not None:
            selftest.validate(examples, allow_case=_generated(files, config))
            return digest(examples)

    def _read(self, key):
        path = self.root / (key + ".json")
        try:
            with os.fdopen(
                os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb"
            ) as source:
                if not S_ISREG(os.fstat(source.fileno()).st_mode):
                    return None
                raw = source.read(2049)
                if len(raw) > 2048:
                    return None
                state = json.loads(raw, object_pairs_hook=scope.unique)
        except FileNotFoundError:
            return {}
        except (OSError, ValueError, RecursionError):
            return None
        if (
            not isinstance(state, dict)
            or state.keys() != {"binding", "examples", "revision", "status"}
            or not all(
                isinstance(state[key], str) and _SHA256.fullmatch(state[key])
                for key in ("binding", "examples")
            )
            or not isinstance(state["revision"], str)
            or not _REVISION.fullmatch(state["revision"])
            or state["status"]
            not in ("running", "error", "failed", "incomplete", "stale", "passed")
        ):
            return None
        return state

    def read(
        self,
        files,
        config,
        binding,
        examples_sha=None,
        *,
        dedicated=False,
        draft=None,
    ):
        if self.root.is_symlink():
            return _view("error"), None
        key = self._key(files, config, dedicated)
        state = self._read(key)
        # A completed self-test in a sibling tab does not replace this tab's
        # own proof. A restart, external writer or corrupt file still fails closed.
        if (
            draft is not None
            and key in draft
            and state
            and self._latest.get(key) == state
        ):
            state = draft[key]
        if state is None:
            return _view("error"), None
        if not state:
            status = "required" if _generated(files, config) else "untested"
            return _view(status), {}
        return _view(_status(state, binding, examples_sha)), state

    @contextmanager
    def locked(self, files, config, *, dedicated=False):
        self.root.mkdir(exist_ok=True, mode=0o700)
        if self.root.is_symlink():
            raise ValueError("无法保存评测器自测状态")
        key = self._key(files, config, dedicated)
        with os.fdopen(
            os.open(
                self.root / (key + ".lock"),
                os.O_RDONLY | os.O_CREAT | os.O_NOFOLLOW | os.O_NONBLOCK,
                0o600,
            ),
            "rb",
        ) as handle:
            if not S_ISREG(os.fstat(handle.fileno()).st_mode):
                raise ValueError("无法保存评测器自测状态")
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
            yield self.root / (key + ".json")

    def run(self, files, config, binding, examples, *, draft=None):
        examples_sha = self.examples_sha(files, config, examples)
        if selftest.timed.matches(files, config):
            result = selftest.run(files, config, examples)
            gate, _ = self.read(files, config, binding, dedicated=True)
            return result | {"selftestGate": gate}
        with self.locked(files, config) as path:

            def record(data):
                save(path, data)
                if draft is not None:
                    draft[path.stem] = data
                    self._latest[path.stem] = data
                    self._latest.move_to_end(path.stem)
                    if len(self._latest) > 128:
                        self._latest.popitem(last=False)

            if not examples:
                result = selftest.run(files, config, examples)
                gate, evidence = self.read(files, config, binding, draft=draft)
                if (
                    evidence
                    and evidence["status"] == "passed"
                    and evidence["binding"] == binding
                ):
                    record(evidence | {"status": "stale"})
                    gate = _view("stale")
                return result | {"selftestGate": gate}
            evidence = {
                "binding": binding,
                "examples": examples_sha,
                "revision": uuid4().hex,
            }
            # A process that exits or raises before completing the self-test
            # leaves no usable pass for the previous plan.
            record(evidence | {"status": "running"})
            try:
                result = selftest.run(files, config, examples)
            except (ValueError, OSError):
                record(evidence | {"status": "error"})
                raise
            status = result["status"]
            record(evidence | {"status": status})
            return result | {"selftestGate": _view(status)}
