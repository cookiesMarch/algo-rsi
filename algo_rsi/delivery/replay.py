"""Offline reconstruction: only registered local source and rendered rules execute."""

import re
import subprocess
from pathlib import Path

from algo_rsi.problems import Problem
from algo_rsi.rules import render_rule

from . import _evaluate, _git


def restore(problem: Problem, root: Path, path: Path, sha: str) -> dict:
    """Use the immutable baseline blobs even if HEAD has since moved."""
    if not re.fullmatch("[a-f0-9]{40}", sha):
        raise ValueError("invalid_base")
    names = _git(
        root, "ls-tree", "-r", "--name-only", sha, "--", problem.id, "tests"
    ).splitlines()
    files = {
        name: _git(root, "cat-file", "blob", f"{sha}:{name}")
        for name in names
        if name.startswith(problem.id + "/") and name.endswith(".py")
    }
    # Never materialize a path or source from the archive before the full allow-list check.
    problem.check_source(files)
    adapter = problem.adapter
    if files[adapter.TARGET] != render_rule(adapter.BASELINE_RULE, scenario=problem.id):
        raise ValueError("source_drift")
    (path / problem.id).mkdir()
    for name, source in files.items():
        (path / name).write_text(source)
    tests = [n for n in names if n.startswith("tests/") and n.endswith(".py")]
    return {
        "sha": sha,
        "files": files,
        "target": adapter.locate(files),
        "tests": tests,
        "testCommand": "uv run --frozen pytest",
    }


def reproduce(
    problem: Problem,
    path: Path,
    rule: object,
    seeds: list[int],
    *,
    dataset: list[dict] | None = None,
) -> dict:
    (path / problem.adapter.TARGET).write_text(render_rule(rule, scenario=problem.id))
    return _evaluate(problem, path, seeds, dataset=dataset)


def patch(problem: Problem, path: Path, parent: object, child: object) -> str:
    for prefix, rule in zip(("a", "b"), (parent, child), strict=True):
        target = path / prefix / problem.adapter.TARGET
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(render_rule(rule, scenario=problem.id))
    diff = subprocess.run(
        [
            "git",
            "diff",
            "--no-index",
            "--full-index",
            "--no-prefix",
            "--no-ext-diff",
            "--no-textconv",
            "a/" + problem.adapter.TARGET,
            "b/" + problem.adapter.TARGET,
        ],
        cwd=path,
        capture_output=True,
        check=False,
        timeout=10,
    )
    if diff.returncode != 1:
        raise ValueError("invalid_patch")
    return diff.stdout.decode()
