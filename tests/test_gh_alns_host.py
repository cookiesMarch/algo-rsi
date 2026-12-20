"""Admission and host wire checks without launching a solver or opening a dataset."""

import pytest

from algo_rsi.projects import gh_alns, gh_native


@pytest.fixture
def original_source():
    return (gh_alns.ROOT / "policy.py").read_text(encoding="utf-8")


def test_all_registered_policy_returns_can_change(original_source):
    gh_alns.validate(original_source)
    candidate = (
        original_source.replace(
            "32, 10, 40, 1",
            "(48, 8, 32, 2) if mean_window < 10000 else (24, 10, 50, 0)",
        )
        .replace("extra + 0.15 * delay", "extra + max(0, delay - 4) - 0.1 * slack")
        .replace("0.5 * space + 0.35 * window", "0.7 * space + 0.2 * window")
        .replace(
            "(-100000000 if single else -regret) if use_regret else extra",
            "-regret if use_regret and not single else extra - slack",
        )
        .replace("after < before", "move != 2 and abs(after - before) < 8")
        .replace(
            "loss <= threshold", "loss <= 1.1 * threshold if stale < 15 else loss < 0"
        )
        .replace("0.8 * weight + 0.2 * reward", "min(10, 0.7 * weight + 0.3 * reward)")
    )
    gh_alns.validate(candidate)


@pytest.mark.parametrize(
    ("old", "new"),
    [
        ("return 32, 10, 40, 1", "return 500, 10, 40, 1"),
        ("return 32, 10, 40, 1", "return 40, 30, 20, 1"),
        ("return 32, 10, 40, 1", "return True, 10, 40, 1"),
        ("return after < before", "return after - before"),
        ("return loss <= threshold", "return not extra"),
        ("return extra + 0.15 * delay", "return abs(extra, slack)"),
        ("return extra + 0.15 * delay", "return (extra, delay)"),
        ("return extra + 0.15 * delay", "return 2**delay"),
        ("return extra + 0.15 * delay", "return extra.real"),
        ("return extra + 0.15 * delay", "return [extra][0]"),
        ("return extra + 0.15 * delay", "value = 4\n    return value"),
        (
            "return extra + 0.15 * delay",
            "return 4\n\n# EVOLVE-BLOCK-END: construct\ndef another():\n    pass",
        ),
        (
            "def selection(weight, reward, progress):",
            "def selection(weight, reward, progress=2):",
        ),
        ('"""Update the sampled', '"""Changed outside the block. Update the sampled'),
    ],
)
def test_rejects_unapproved_edits(original_source, old, new):
    assert old in original_source
    with pytest.raises(ValueError):
        gh_alns.validate(original_source.replace(old, new))


def test_uses_original_branch_and_forwards_only_the_case(monkeypatch, original_source):
    cases = []
    expected = {
        "seed": 42,
        "iterations": 31,
        "trace": [[5_000_000_000, 470, 1]],
        "routes": [list(range(1, 1001))],
        "elapsed_ns": 5_000_000_001,
        "fixed_iterations": None,
    }

    def sandbox(request, files, command, *, deadline):
        assert command is gh_alns._command
        assert deadline == 200
        assert set(files) == {
            "solver.py",
            "judge.py",
            "original_policy.py",
            "policy.py",
        }
        cases.append((request, files))
        return expected

    monkeypatch.setattr(gh_native, "monotonic", lambda: 100)
    monkeypatch.setattr(gh_native, "_run_sandbox", sandbox)
    row = {
        "name": "C1_10_1",
        "raw": "demo",
        "sha256": "0" * 64,
        "original": True,
        "secret": True,
    }
    candidate = original_source.replace("32, 10, 40, 1", "48, 10, 40, 1")
    for source in (None, candidate):
        assert gh_alns.solve(row, source, deadline=200) == expected
    keys = {"name", "raw", "sha256", "original"}
    [(baseline, base_files), (trial, trial_files)] = cases
    assert set(baseline) == set(trial) == keys
    assert baseline["original"] is True and trial["original"] is False
    assert base_files | {"policy.py": candidate} == trial_files


def test_stops_expired_work_before_spawning(monkeypatch):
    monkeypatch.setattr(gh_native, "monotonic", lambda: 200)
    with pytest.raises(ValueError, match="总时间预算"):
        gh_alns.solve({}, None, deadline=200)


def test_checks_environment_without_sharing_a_case(monkeypatch):
    def sandbox(request, files, command):
        assert request is None
        assert command is gh_alns._command
        assert set(files) == {
            "solver.py",
            "judge.py",
            "policy.py",
            "original_policy.py",
        }
        return {"ready": True}

    monkeypatch.setattr(gh_native, "_run_sandbox", sandbox)
    gh_alns.check_environment()


def test_rejects_altered_trusted_files(monkeypatch, tmp_path):
    for name in gh_alns._SHA:
        (tmp_path / name).write_text("modified", encoding="utf-8")
    monkeypatch.setattr(gh_alns, "ROOT", tmp_path)
    gh_alns._frozen_sources.cache_clear()
    with pytest.raises(gh_native.RunnerUnavailable, match="登记摘要"):
        gh_alns.check_environment()


def test_sandbox_command_uses_only_the_platform_stdlib(tmp_path):
    command = gh_alns._command(tmp_path)
    assert any(arg.startswith("STDLIB=") for arg in command)
    assert any(arg.startswith("DEFAULT_SITE=") for arg in command)
    assert not any(arg.startswith("SITE=") for arg in command)
    assert command[-1] == gh_native.__file__
