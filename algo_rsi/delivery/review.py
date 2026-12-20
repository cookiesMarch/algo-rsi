"""Apply a verified complete patch on a detached checkout. Publish only after gates."""

import re
import subprocess
from pathlib import Path

from . import Trials, _check, _check_files, _checkout, _git, _regression


def _ref(run_id: str) -> str:
    if not re.fullmatch(r"[a-f0-9]{32}", run_id):
        raise ValueError("invalid_run_id")
    return "refs/heads/codex/review-" + run_id


def retain(trials: Trials, run_id: str, rule: object, patch: str) -> dict:
    trials.check()
    ref = _ref(run_id)
    with _checkout(trials.root, trials.base) as path:
        subprocess.run(
            ["git", "apply", "--index", "-"],
            input=patch.encode(),
            cwd=path,
            check=True,
            timeout=15,
        )
        _check_files(trials.problem, path, trials.base, rule, staged=True)
        regression = _regression(path)
        gate = ["sh", "scripts/check.sh"]
        subprocess.run(gate, cwd=path, capture_output=True, check=True, timeout=180)
        _check_files(trials.problem, path, trials.base, rule, staged=True)
        _git(path, "commit", "-qm", "Review measured priority change")
        sha = _git(path, "rev-parse", "HEAD").strip()
        _check_files(trials.problem, path, sha, rule)
        _check(trials.problem, path, trials.base, sha, rule)
        if _git(path, "rev-parse", "HEAD^").strip() != trials.base:
            raise ValueError("source_drift")
    trials.check()
    _git(trials.root, "update-ref", ref, sha, "0" * 40)
    return {
        "branch": ref.removeprefix("refs/heads/"),
        "sha": sha,
        "regression": regression,
        "gate": {"command": gate, "exit": 0},
    }


def discard(root: Path, run_id: str, sha: str) -> None:
    ref = _ref(run_id)
    if not re.fullmatch("[0-9a-f]{40}", sha):
        raise ValueError("invalid_review")
    if "branch " + ref in _git(root, "worktree", "list", "--porcelain").splitlines():
        raise ValueError("review_checked_out")
    _git(root, "update-ref", "-d", ref, sha)
