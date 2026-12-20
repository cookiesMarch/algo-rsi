"""Trial evidence is accepted only from the exact, known pre-commit gate."""

import subprocess
import sys
from pathlib import Path
from unittest.mock import MagicMock

import pytest

from algo_rsi import delivery

CHECKS = ("tests/test_rules.py", "tests/test_scheduling.py")
FOCUSED = {
    "command": ["uv", "run", "--frozen", "pytest", *CHECKS],
    "exit": 0,
    "log": "2 passed",
}
OUTPUT = b"""Project guidance OK
Resolved 36 packages in 3ms
======================== test session starts ========================
testpaths: tests
collected 201 items

tests/test_rules.py ..                        [ 40%]
tests/test_scheduling.py ...                  [100%]
===================== 201 passed in 63.23s (0:01:03) =====================
All checks passed!
"""


def test_exact_global_hook_and_staged_gate_required(tmp_path, monkeypatch):
    gate = tmp_path / "scripts/check.sh"
    gate.parent.mkdir()
    gate.write_bytes(Path("scripts/check.sh").read_bytes())
    for item in CHECKS:
        path = tmp_path / item
        path.parent.mkdir(exist_ok=True)
        path.touch()
    # Model Git path discovery without creating or modifying any actual hook.
    hooks, hook = MagicMock(), MagicMock()
    hooks.__truediv__.return_value = hook
    hook.is_symlink.return_value = False
    hook.read_bytes.return_value = b"approved dispatcher"
    hook.__fspath__.return_value = sys.executable
    monkeypatch.delenv("PYTEST_ADDOPTS", raising=False)
    monkeypatch.setattr(
        delivery, "_HOOK_SHA", delivery.sha256(hook.read_bytes()).hexdigest()
    )
    monkeypatch.setattr(
        delivery, "Path", {"global": hooks, "effective": hook}.__getitem__
    )
    discovery = {
        "config": "global",
        "rev-parse": "effective",
        "cat-file": gate.read_text(),
    }
    monkeypatch.setattr(delivery, "_git", lambda _, *args: discovery[args[0]])
    assert delivery._trial_checks(tmp_path, "scheduling") == CHECKS

    hook.__fspath__.return_value = str(gate)  # Non-executable temporary file
    assert not delivery._trial_checks(tmp_path, "scheduling")
    hook.__fspath__.return_value = sys.executable
    hook.read_bytes.return_value = b"changed dispatcher"
    assert not delivery._trial_checks(tmp_path, "scheduling")
    hook.read_bytes.return_value = b"approved dispatcher"
    discovery["cat-file"] = "other version"
    assert not delivery._trial_checks(tmp_path, "scheduling")
    discovery["cat-file"] = gate.read_text() + "# different version"
    gate.write_text(discovery["cat-file"])
    assert not delivery._trial_checks(tmp_path, "scheduling")


@pytest.fixture
def commit(monkeypatch):
    calls = []

    def run(command, **options):
        calls.append(command)
        return subprocess.CompletedProcess(command, 0, stdout=OUTPUT)

    monkeypatch.setattr(delivery.subprocess, "run", run)
    monkeypatch.setattr(delivery, "_trial_checks", lambda *_: CHECKS)
    return calls


def test_full_hook_receipt_preserves_focused_evidence(tmp_path, commit):
    result = delivery._commit_trial(tmp_path, "scheduling", CHECKS, FOCUSED)
    assert commit == [["git", "commit", "-qm", "Evaluate priority rule"]]
    assert result["command"] == ["uv", "run", "--frozen", "pytest"]
    assert result["exit"] == 0 and result["log"] == "201 passed"
    assert result["focused"] == FOCUSED
    assert result["gate"]["exit"] == 0
    assert result["gate"]["command"] == ["sh", "scripts/check.sh"]


@pytest.mark.parametrize(
    "missing",
    [
        b"testpaths: tests",
        b"collected 201 items",
        b"201 passed",
        b"Project guidance OK",
        b"All checks passed!",
        b"tests/test_scheduling.py",
    ],
)
def test_missing_output_reverts_to_full_regression(
    tmp_path, commit, monkeypatch, missing
):
    def run(command, **options):
        commit.append(command)
        return subprocess.CompletedProcess(
            command, 0, stdout=OUTPUT.replace(missing, b"")
        )

    monkeypatch.setattr(delivery.subprocess, "run", run)
    result = delivery._commit_trial(tmp_path, "scheduling", CHECKS, FOCUSED)
    assert len(commit) == 2
    assert (
        result["command"]
        == commit[1]
        == ["uv", "run", "--frozen", "pytest", "-q", "--tb=no"]
    )


def test_mismatched_or_duplicated_test_counts_are_not_proof():
    assert (
        delivery._verified_count(OUTPUT.replace(b"201 items", b"202 items"), CHECKS)
        is None
    )
    assert delivery._verified_count(OUTPUT + OUTPUT, CHECKS) is None


def test_hook_drift_and_unknown_configuration_preserve_full_check(
    tmp_path, commit, monkeypatch
):
    monkeypatch.setattr(delivery, "_trial_checks", lambda *_: ())
    delivery._commit_trial(tmp_path, "scheduling", CHECKS, FOCUSED)
    assert len(commit) == 2 and "pytest" in commit[1]
    reg = {"exit": 0, "command": ["uv", "run", "--frozen", "pytest"], "log": "1 passed"}
    assert delivery._commit_trial(tmp_path, "scheduling", (), reg) == reg
    assert len(commit) == 3


@pytest.mark.parametrize("timeout", [True, False])
def test_failure_blocks_with_redacted_evidence(tmp_path, monkeypatch, timeout):
    def run(command, **options):
        if timeout:
            raise subprocess.TimeoutExpired(command, 180, output=b"private")
        return subprocess.CompletedProcess(command, 1, stdout=OUTPUT + b"private")

    monkeypatch.setattr(delivery.subprocess, "run", run)
    with pytest.raises(delivery.RegressionFailed) as exc:
        delivery._commit_trial(tmp_path, "scheduling", CHECKS, FOCUSED)
    assert exc.value.regression["exit"] == (None if timeout else 1)
    assert "private" not in str(exc.value.regression)
