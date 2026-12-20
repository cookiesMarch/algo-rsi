"""Trial commits in temporary detached worktrees of the registered project."""

import json
import os
import re
import subprocess
import sys
import tempfile
from collections.abc import Iterable, Iterator
from contextlib import contextmanager
from hashlib import sha256
from pathlib import Path

from algo_rsi.problems import DEFAULT, Problem, resolve
from algo_rsi.rules import apply_rule, render_rule


def _git(root: Path, *args: str) -> str:
    return subprocess.check_output(
        ["git", *args], cwd=root, stderr=subprocess.PIPE, timeout=180
    ).decode()


@contextmanager
def _checkout(root: Path, sha: str) -> Iterator[Path]:
    with tempfile.TemporaryDirectory(prefix="rsi-") as tmp:
        path = Path(tmp) / "trial"
        _git(root, "worktree", "add", "-q", "--detach", str(path), sha)
        try:
            yield path
        finally:
            _git(root, "worktree", "remove", "--force", str(path))


def _check_files(
    problem: Problem, path: Path, sha: str, rule: object, *, staged: bool = False
) -> None:
    expected = render_rule(rule, scenario=problem.id)
    target = path / problem.adapter.TARGET
    if (
        _git(path, "rev-parse", "HEAD").strip() != sha
        or _git(path, "status", "--porcelain")
        != (f"M  {problem.adapter.TARGET}\n" if staged else "")
        or target.is_symlink()
        or target.read_bytes() != expected.encode()
        or _git(path, "cat-file", "blob", f":{problem.adapter.TARGET}") != expected
    ):
        raise ValueError("source_drift")


def _evaluate(
    problem: Problem,
    path: Path,
    seeds: Iterable[int],
    *,
    dataset: list[dict] | None = None,
) -> dict:
    seeds = list(seeds)
    request = {"seeds": seeds}
    if dataset is not None:
        if seeds != list(problem.adapter.DEV_SEEDS[: len(dataset)]):
            raise ValueError("development_only")
        request["dataset"] = dataset
    raw = subprocess.check_output(
        [sys.executable, "-B", "-E", "-S", "-m", problem.id],
        cwd=path,
        input=json.dumps(request).encode(),
        timeout=60,
    )
    result = json.loads(raw)
    if [case["seed"] for case in result["cases"]] != seeds:
        raise ValueError("unexpected_cases")
    if (
        dataset is not None
        and [case["instance"] for case in result["cases"]] != dataset
    ):
        raise ValueError("unexpected_dataset")
    if type(result["calls"]) is not int or result["calls"] < 1:
        raise ValueError("priority_not_called")
    return result


def _diff(root: Path, start: str, end: str) -> str:
    return _git(
        root, "diff", "--full-index", "--no-ext-diff", "--no-textconv", start, end
    )


def _check(problem: Problem, root: Path, base: str, sha: str, rule: object) -> None:
    if not isinstance(sha, str) or not re.fullmatch("[0-9a-f]{40}", sha):
        raise ValueError("source_drift")
    expected = render_rule(rule, scenario=problem.id)
    try:
        if (
            _git(root, "rev-parse", f"{sha}^{{commit}}").strip() != sha
            or _git(root, "merge-base", sha, base).strip() != base
            or _git(root, "diff", "--no-renames", "--name-only", base, sha).splitlines()
            != ([] if base == sha else [problem.adapter.TARGET])
            or not _git(root, "ls-tree", sha, "--", problem.adapter.TARGET).startswith(
                "100644 blob "
            )
            or _git(root, "cat-file", "blob", f"{sha}:{problem.adapter.TARGET}")
            != expected
        ):
            raise ValueError("source_drift")
    except subprocess.CalledProcessError as exc:
        raise ValueError("source_drift") from exc


class RegressionFailed(ValueError):
    def __init__(self, regression):
        self.regression = regression
        super().__init__("regression_failed")


def _regression(path: Path, *tests: str) -> dict:
    command = ["uv", "run", "--frozen", "pytest", "-q", "--tb=no", *tests]
    try:
        test = subprocess.run(
            command, check=False, cwd=path, capture_output=True, timeout=180
        )
    except subprocess.TimeoutExpired as error:
        raise RegressionFailed(
            {"command": command, "exit": None, "log": "timeout"}
        ) from error
    # Keep the test counts. Exclude paths, diagnostics, timings and arbitrary test output.
    counts = re.findall(
        r"(?m)^(?:=+ )?([0-9]+ (?:passed|failed|error[s]?))(?:,| in |$)",
        test.stdout.decode(errors="replace"),
    )
    log = counts[-1] if counts else f"pytest exit {test.returncode}"
    regression = {"command": command, "exit": test.returncode, "log": log}
    if test.returncode:
        raise RegressionFailed(regression)
    return regression


# These digests pin the reviewed global dispatcher and the project script.
# Any other setup keeps the original full pytest run before committing.
_HOOK_SHA = "6780241f5144d12efacfb6b326066e6dbb38c865faaec33d0ac4a928a021d809"
_GATE_SHA = "52728b5a19b474f790739bf6e609308cafab257a537852a0227cddbc37b438c5"


def _trial_checks(path: Path, scenario: str) -> tuple[str, ...]:
    test = "baseline" if scenario == DEFAULT else scenario
    checks = ("tests/test_rules.py", f"tests/test_{test}.py")
    gate = path / "scripts/check.sh"
    if not gate.is_file() or os.environ.get("PYTEST_ADDOPTS"):
        return ()
    try:
        hooks = Path(
            _git(
                path, "config", "--global", "--path", "--get", "core.hooksPath"
            ).strip()
        )
        hook = Path(
            _git(
                path,
                "rev-parse",
                "--path-format=absolute",
                "--git-path",
                "hooks/pre-commit",
            ).strip()
        )
        if (
            hook.is_absolute()
            and hook == hooks / "pre-commit"
            and hook.is_file()
            and not hook.is_symlink()
            and os.access(hook, os.X_OK)
            and sha256(hook.read_bytes()).hexdigest() == _HOOK_SHA
            # The dispatcher uses exec sh scripts/check.sh, so the script needs
            # read permission, not an executable bit.
            and not gate.is_symlink()
            and not gate.parent.is_symlink()
            and sha256(gate.read_bytes()).hexdigest() == _GATE_SHA
            and _git(path, "cat-file", "blob", ":scripts/check.sh").encode()
            == gate.read_bytes()
            and all((path / name).is_file() for name in checks)
        ):
            return checks
    except (OSError, UnicodeError, subprocess.SubprocessError):
        return ()
    return ()


def _verified_count(output: bytes, checks: tuple[str, ...]) -> str | None:
    lines = output.decode(errors="replace").splitlines()
    collected = [
        m[1]
        for line in lines
        if (m := re.fullmatch(r"collected ([1-9][0-9]*) items", line))
    ]
    passed = [
        m[1]
        for line in lines
        if (
            m := re.fullmatch(
                r"=+ ([1-9][0-9]*) passed in [0-9.]+s(?: [(][0-9:]+[)])? =+", line
            )
        )
    ]
    if (
        collected == passed
        and len(passed) == 1
        and "Project guidance OK" in lines
        and "testpaths: tests" in lines
        and "All checks passed!" in lines
        and all(any(line.startswith(name + " ") for line in lines) for name in checks)
    ):
        return f"{passed[0]} passed"
    return None


def _commit_trial(
    path: Path, scenario: str, checks: tuple[str, ...], regression: dict
) -> dict:
    command = ["git", "commit", "-qm", "Evaluate priority rule"]
    try:
        result = subprocess.run(
            command,
            cwd=path,
            check=False,
            timeout=180,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
        )
    except subprocess.TimeoutExpired as error:
        raise RegressionFailed(
            {"command": command, "exit": None, "log": "timeout"}
        ) from error
    if result.returncode:
        raise RegressionFailed(
            {"command": command, "exit": result.returncode, "log": "commit failed"}
        )
    if not checks:
        return regression
    log = _verified_count(result.stdout, checks)
    if not log or _trial_checks(path, scenario) != checks:
        # Incomplete evidence cannot promote the focused run to a full suite.
        return _regression(path)
    return {
        "command": ["uv", "run", "--frozen", "pytest"],
        "exit": 0,
        "log": log,
        "focused": regression,
        "gate": {
            "command": ["sh", "scripts/check.sh"],
            "exit": 0,
            "via": "git pre-commit",
            "hookSha256": _HOOK_SHA,
            "scriptSha256": _GATE_SHA,
        },
    }


class Trials:
    def __init__(
        self,
        root: Path,
        base: str,
        *,
        scenario: str = DEFAULT,
        dataset: list[dict] | None = None,
    ):
        self.problem = resolve(scenario)
        self.dataset = (
            self.problem.upload.validate_dataset(dataset)
            if dataset is not None
            else None
        )
        seeds = tuple(self.problem.adapter.DEV_SEEDS)
        self.development_seeds = (
            seeds if dataset is None else seeds[: len(self.dataset)]
        )
        self.root = Path(root).resolve()
        self.base = base

    def check(self) -> None:
        adapter = self.problem.adapter
        _check_files(self.problem, self.root, self.base, adapter.BASELINE_RULE)
        _check(self.problem, self.root, self.base, self.base, adapter.BASELINE_RULE)
        self.problem.check_source(adapter.project(self.root)["files"])

    def evaluate(self, sha: str, rule: object, seeds: Iterable[int]) -> dict:
        self.check()
        _check(self.problem, self.root, self.base, sha, rule)
        with _checkout(self.root, sha) as path:
            _check_files(self.problem, path, sha, rule)
            seeds = tuple(seeds)
            dataset = self.dataset if seeds == self.development_seeds else None
            result = _evaluate(self.problem, path, seeds, dataset=dataset)
        self.check()
        return result

    def trial(
        self,
        parent: str,
        parent_rule: object,
        rule: object,
        *,
        seen: Iterable[object] = (),
    ) -> dict:
        self.check()
        _check(self.problem, self.root, self.base, parent, parent_rule)
        with _checkout(self.root, parent) as path:
            _check_files(self.problem, path, parent, parent_rule)
            target = path / self.problem.adapter.TARGET
            source = apply_rule(
                target.read_bytes().decode(),
                parent_rule,
                rule,
                scenario=self.problem.id,
                seen=seen,
            )
            target.write_bytes(source.encode())
            _git(path, "add", "--", self.problem.adapter.TARGET)
            checks = _trial_checks(path, self.problem.id)
            regression = _regression(path, *checks)
            _check_files(self.problem, path, parent, rule, staged=True)
            evaluation = _evaluate(
                self.problem, path, self.development_seeds, dataset=self.dataset
            )
            _check_files(self.problem, path, parent, rule, staged=True)
            regression = _commit_trial(path, self.problem.id, checks, regression)
            sha = _git(path, "rev-parse", "HEAD").strip()
            _check_files(self.problem, path, sha, rule)
            _check(self.problem, path, self.base, sha, rule)
            if _git(path, "rev-parse", sha + "^").strip() != parent:
                raise ValueError("source_drift")
            self.check()
            return {
                "sha": sha,
                "source": source,
                "sha256": sha256(source.encode()).hexdigest(),
                "diff": _diff(path, parent, sha),
                "patch": _diff(path, self.base, sha),
                "regression": regression,
                "evaluation": evaluation,
            }
