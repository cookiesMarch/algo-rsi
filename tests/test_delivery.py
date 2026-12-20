"""Exercise trial commits on a disposable repository with a small regression suite."""

import shutil
import subprocess
from pathlib import Path

import pytest

from algo_rsi.delivery import Trials
from algo_rsi.rules import BASELINE_RULE, render_rule
from vrptw.adapter import DEV_SEEDS
from vrptw.project import TARGET


def git(root, *args):
    return subprocess.check_output(["git", *args], cwd=root, text=True).strip()


@pytest.fixture
def repo(tmp_path):
    git(tmp_path, "init", "-q")
    git(tmp_path, "config", "user.name", "Fixture")
    git(tmp_path, "config", "user.email", "fixture@example.invalid")
    for name in ("pyproject.toml", "uv.lock", ".python-version", ".gitignore"):
        shutil.copy(name, tmp_path)
    for path in Path("vrptw").glob("*.py"):
        (tmp_path / "vrptw").mkdir(exist_ok=True)
        shutil.copy(path, tmp_path / path)
    (tmp_path / TARGET).write_text(render_rule(BASELINE_RULE))
    (tmp_path / "tests").mkdir()
    (tmp_path / "tests/test_baseline.py").write_text(
        "from vrptw.priority import priority\n"
        "def test_priority(): assert isinstance(priority(1., 2., 3, 4), (int, float))\n"
    )
    git(tmp_path, "add", ".")
    git(tmp_path, "commit", "-qm", "registered baseline")
    return tmp_path


def test_isolated_commit_and_two_diffs_run_real_solver(repo):
    base = git(repo, "rev-parse", "HEAD")
    trials = Trials(repo, base)
    baseline = trials.evaluate(base, BASELINE_RULE, DEV_SEEDS)
    original = git(repo, "worktree", "list", "--porcelain")
    first = trials.trial(base, BASELINE_RULE, "demand")
    second = trials.trial(first["sha"], "demand", ["-", 0, "due"])
    assert git(repo, "rev-parse", second["sha"] + "^") == first["sha"]
    assert git(repo, "diff", "--name-only", base, second["sha"]) == TARGET
    assert "-    return demand" in second["diff"]
    assert "-    return second - cost" in second["patch"]
    assert "+    return 0 - due" in second["patch"]
    for result in [first, second]:
        assert result["regression"]["exit"] == 0
        score = result["evaluation"]
        assert score["valid"] and score["calls"] > 0
        assert [c["seed"] for c in score["cases"]] == list(DEV_SEEDS)
        assert score["cases"] != baseline["cases"]
    assert git(repo, "worktree", "list", "--porcelain") == original
    assert not git(repo, "status", "--porcelain")


def test_detect_drift_before_any_trial_or_evaluation(repo):
    base = git(repo, "rev-parse", "HEAD")
    trials = Trials(repo, base)
    target = repo / TARGET
    target.write_bytes(target.read_bytes().replace(b"\n", b"\r\n"))
    with pytest.raises(ValueError, match="source_drift"):
        trials.trial(base, BASELINE_RULE, "due")
    git(repo, "restore", "--", TARGET)
    (repo / "vrptw/judge.py").write_text("pass\n")
    git(repo, "commit", "-qam", "drift")
    with pytest.raises(ValueError, match="source_drift"):
        trials.evaluate(base, BASELINE_RULE, DEV_SEEDS)
    bad = git(repo, "rev-parse", "HEAD")
    git(repo, "switch", "-q", "--detach", base)
    for parent, rule in [
        (base[:8], BASELINE_RULE),
        (bad, BASELINE_RULE),
        (base, "due"),
    ]:
        with pytest.raises(ValueError, match="source_drift"):
            trials.trial(parent, rule, "demand")


def test_regression_cannot_replace_source_being_scored(repo):
    (repo / "tests/test_baseline.py").write_text(
        "from pathlib import Path\n"
        "def test_changed_during_regression():\n"
        '    Path("vrptw/priority.py").write_text(' + repr(render_rule("due")) + ")\n"
    )
    git(repo, "commit", "-qam", "simulate source drift during regression")
    base = git(repo, "rev-parse", "HEAD")
    with pytest.raises(ValueError, match="source_drift"):
        Trials(repo, base).trial(base, BASELINE_RULE, "demand")
