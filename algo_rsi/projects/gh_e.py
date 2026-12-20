"""Registered GH1000 ALNS V2 study with full algorithm module evolution."""

from concurrent.futures import ThreadPoolExecutor
from functools import cache
from hashlib import sha256
from importlib import import_module
from math import isfinite
from pathlib import Path
from time import monotonic

from algo_rsi.experiment.records import digest
from algo_rsi.limits import MAX_SEARCH_CALLS

from . import gh_b, scope
from .scope import check

ROOT = Path(__file__).resolve().parents[2] / "examples/gh1000-e"
SPEC = gh_b.SPEC | {
    "kind": "alns",
    "version": 2,
    "objective": "totalDistance",
    "algorithmMode": "full",
}
ISLAND_FOCUS = (
    "初始构造与可行性",
    "邻域与局部搜索",
    "破坏修复与自适应选择",
    "搜索控制与时间分配",
    "自由探索与结构创新",
)
MODULES = frozenset({"algorithm.py", "operators.py", "policy.py"})
BASELINE_SOURCE = "alns-v2"
MAX_CALLS = MAX_SEARCH_CALLS
MAX_ITERATIONS = 600
PROJECT_SHA = "9928b8713a4edc772d449e47fcb7afd7b940adaada71a896c25bd879144f2c60"
DEVELOPMENT_SHA = "4833d9ba36fbe48640bc075a2da53736498cdf33debd510752fc80b6ae436ef6"
TEST_SHA = "8cad25b61860f8dfcbbb56676f31a3ca3a2b51ef463454b4696163d33c0fe201"


@cache
def _reference():
    # Search workers must recognize protected development files without opening
    # the holdout. Scope loading in the workspace performs full-tree checks.
    files = {
        path.name: path.read_bytes().decode()
        for path in ROOT.iterdir()
        if path.name != "test.json" and path.suffix.lower() in scope.EXTENSIONS
    }
    check(
        digest(files) == DEVELOPMENT_SHA,
        "GH1000 ALNS V2 登记项目摘要不符",
    )
    return files, scope.manifest(files)


def matches(files, config, *, development_only=False):
    if (
        config.get("direction") != "min"
        or config.get("entry") != "solver.py:solve"
        or config.get("evaluator") != "judge.py:evaluate"
        or config.get("targets") != sorted(f"{name}#module" for name in MODULES)
        or "interfaces.py" not in files
        or not ROOT.is_dir()
    ):
        return False
    reference, frozen = _reference()
    if config != frozen:
        return False
    if development_only and frozen["test"] not in files:
        # The private worker stages Python files and the development set only.
        names = {
            name
            for name in reference
            if name.endswith(".py") or name == frozen["development"]
        }
    else:
        names = reference.keys() | {frozen["test"]}
        test = files.get(frozen["test"], "")
        if sha256(test.encode()).hexdigest() != TEST_SHA:
            return False
    return files.keys() == names and all(
        files[name] == reference[name] for name in names - MODULES - {frozen["test"]}
    )


def require_original(files, config):
    check(
        matches(files, config) and digest(files) == PROJECT_SHA,
        "GH1000 ALNS V2 实验须从登记原版开始",
    )


def validate(files):
    from . import gh_e_runner

    return gh_e_runner.validate(files)


def check_environment():
    from . import gh_e_runner

    gh_e_runner.check_environment()


def proposal_context(files, baseline):
    return {
        "interfaces": {"interfaces.py": files["interfaces.py"]},
        "searchGuards": {
            "vehicles": {
                "direction": "min",
                "perInstance": [
                    row["vehicles"] for row in baseline["artifacts"]["instances"]
                ],
            },
        },
        "protocol": (
            "ALNS V2; minimize six development case distances with fixed seed 42 "
            "and 5 seconds per instance including initialization. Do not exceed "
            "the case vehicle cap. Publish physical feasible routes throughout "
            "search so the trusted runner can retain the best compliant route. "
            "Editable modules are algorithm.py, operators.py and policy.py."
        ),
    }


def _caps(base):
    return (
        [None] * SPEC["workers"]
        if base is None
        else [row["vehicles"] for row in base["artifacts"]["instances"]]
    )


@cache
def _judge():
    _reference()
    return import_module("examples.gh1000-e.judge")


def _measure(cases, files, base=None, *, phase, deadline=None):
    from . import gh_e_runner

    start = monotonic()
    # Expose only the modules the runner needs, including for final assessment.
    source = {name: files[name] for name in MODULES}

    def solve(case, cap):
        return gh_e_runner.solve(case, source, vehicle_cap=cap, deadline=deadline)

    with ThreadPoolExecutor(max_workers=SPEC["workers"]) as pool:
        rows = list(pool.map(solve, cases, _caps(base)))
    return gh_b._result(
        rows,
        round(monotonic() - start, 6),
        base,
        phase=phase,
        judge=_judge(),
        direction="min",
    )


def _replay(cases, saved, base=None, *, phase):
    from . import gh_e_runner

    try:
        artifacts = saved["artifacts"]
        seconds = artifacts["stages"][0]["seconds"]
        check(type(seconds) in (float, int) and isfinite(seconds) and seconds >= 0)
        rows = [
            gh_e_runner.replay_row(case, row, vehicle_cap=cap)
            for case, row, cap in zip(
                cases, artifacts["instances"], _caps(base), strict=True
            )
        ]
        check(
            all(row["runtime_ns"] <= (seconds + 1e-6) * 1e9 for row in rows),
            "ALNS V2 实例耗时超过阶段耗时",
        )
        result = gh_b._result(
            rows, seconds, base, phase=phase, judge=_judge(), direction="min"
        )
        check(digest(result) == digest(saved), "ALNS V2 记录与路线复核不符")
        return result
    except (IndexError, KeyError, TypeError, OverflowError) as exc:
        raise ValueError("ALNS V2 阶段或实例证据不完整") from exc


def baseline(files, config):
    require_original(files, config)
    validate(files)
    return _measure(gh_b._cases(files, config), files, phase="full") | {
        "baselineSource": BASELINE_SOURCE,
    }


def _replay_baseline(cases, saved):
    check(
        isinstance(saved, dict) and saved.get("baselineSource") == BASELINE_SOURCE,
        "ALNS V2 原版基线回执缺失",
    )
    result = _replay(
        cases, {k: v for k, v in saved.items() if k != "baselineSource"}, phase="full"
    )
    check(result["valid"], "ALNS V2 原版基线无效")
    return result | {"baselineSource": BASELINE_SOURCE}


def measure(files, config, *, deadline=None, baseline=None, verified_baseline=False):
    check(matches(files, config, development_only=True), "ALNS V2 开发项目与登记不符")
    cases = gh_b._cases(files, config)
    # The private worker grant carries the host's already verified frozen baseline.
    if verified_baseline:
        check(
            isinstance(baseline, dict)
            and baseline.get("baselineSource") == BASELINE_SOURCE
            and baseline.get("valid") is True,
            "ALNS V2 原版基线无效",
        )
    else:
        baseline = _replay_baseline(cases, baseline)
    return _measure(cases, files, baseline, phase="full", deadline=deadline)


def replay(files, config, saved, *, baseline=None):
    check(matches(files, config), "ALNS V2 项目与登记不符")
    cases = gh_b._cases(files, config)
    if baseline is not None:
        return _replay(cases, saved, baseline, phase="full")
    require_original(files, config)
    return _replay_baseline(cases, saved)


def assess(files, config, winner, saved=None):
    require_original(files, config)
    check(matches(winner, config), "ALNS V2 冻结版本与登记不符")

    def measure_holdout(cases, candidate, base=None, *, phase):
        return _measure(
            cases, files if candidate is None else candidate, base, phase=phase
        )

    return gh_b._assess(
        gh_b._cases(files, config, test=True),
        winner,
        saved,
        measure=measure_holdout,
        replay=_replay,
        direction="min",
    )
