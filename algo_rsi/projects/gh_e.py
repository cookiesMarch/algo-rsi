"""Registered GH1000 ALNS V2 study with full algorithm module evolution."""

import ast
from concurrent.futures import ThreadPoolExecutor
from functools import cache
from hashlib import sha256
from importlib import import_module
from math import isfinite
from pathlib import Path
from time import monotonic

from algo_rsi import cancellation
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
# The runner-facing contract is independent of the frozen baseline's internals.
SOLVER_CONTRACT = """Implement algorithm.search(parsed, publish, elapsed, seed, vehicle_cap).
parsed is a built-in list [head, coords, windows, demands].
head is a dict[str, str] with keys SERVICE_TIME, CAPACITY and VEHICLES.
coords, windows and demands are list[list[int]], indexed by node from 0.
Each coords item is [x, y], each windows item is [earliest, latest] for
service start, and each demands item is [demand]. Node 0 is the depot.
The travel cost of an edge is isqrt(100 * ((x - u)**2 + (y - v)**2)).
Use the same integer tenths for travel time and multiply time windows and
service time by ten. Waiting is allowed. Depart at or after depot opening,
serve each customer exactly once within capacity and service-start windows,
and return to the depot by closing. An eligible plan must respect both the
instance VEHICLES limit and vehicle_cap, an int or None for the original run.

publish(routes) takes a complete list or tuple of nonempty lists or tuples of
built-in int customer IDs from 1 to len(coords)-1, without depot IDs. The
runner checks submitted plans independently and retains the best compliant
plan received within the deadline. At most 1024 publications are accepted.
elapsed() returns float seconds since solve started, including initialization.
Return before the 5-second deadline. seed is a supplied int for randomization.
Return a flat dict of up to 96 nonnegative finite numeric diagnostics, with
values at most 2**53 - 1 and ASCII snake_case keys up to 64 characters.
The score comes solely from eligible published routes.
No external I/O is available."""
OBJECTIVE = (
    "Minimize the sum of the six development-instance distances using the same "
    "fixed seed (42), 5-second limit per instance including initialization, "
    "and per-instance vehicle cap measured from the frozen original."
)
MODULES = frozenset({"algorithm.py", "operators.py", "policy.py"})
FULL_TARGETS = frozenset(f"{name}#module" for name in MODULES)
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


def original_snapshot(files, config):
    """Download manifests include the selected scope. Bind that draft to exact P00."""
    if "rsi.json" not in files or not MODULES <= files.keys() or not ROOT.is_dir():
        return files
    reference, registered = _reference()
    if files["rsi.json"] == reference["rsi.json"]:
        return files
    original = files | {"rsi.json": reference["rsi.json"]}
    if digest(original) != PROJECT_SHA:
        return files
    scope.validate_narrowing(reference, config, registered)
    require_original(original, config)
    return original


def check_signatures(files, child, config):
    functions = [k for k in config["targets"] if "#function:" in k]
    if not functions:
        return

    def signature(source):
        fn = ast.parse(source).body[-1]
        return type(fn), ast.dump(fn.args)

    before, after = scope.preview(files, config), scope.preview(child, config)
    check(
        all(signature(before[k]) == signature(after[k]) for k in functions),
        "函数选区须保留调用签名",
    )


def spec(config):
    return SPEC | {"seconds": scope.solve_limit(config, SPEC["seconds"])}


def timed_text(text, config):
    seconds = spec(config)["seconds"]
    if seconds == SPEC["seconds"]:
        return text
    return text.replace("5-second", f"{seconds}-second").replace(
        "by 4.95 seconds", "before the deadline"
    )


def matches(files, config, *, development_only=False):
    if (
        config.get("direction") != "min"
        or config.get("entry") != "solver.py:solve"
        or config.get("evaluator") != "judge.py:evaluate"
        or "interfaces.py" not in files
        or not ROOT.is_dir()
    ):
        return False
    reference, frozen = _reference()
    seconds = config.get("solverSeconds", SPEC["seconds"])
    if type(seconds) is not int or not 1 <= seconds <= SPEC["seconds"]:
        return False
    editable = {"title", "description", "soft", "targets", "solverSeconds"}
    if {k: v for k, v in config.items() if k not in editable} != {
        k: v for k, v in frozen.items() if k not in editable
    }:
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
    if files.keys() != names or not all(
        files[name] == reference[name] for name in names - MODULES - {frozen["test"]}
    ):
        return False
    try:
        scope.validate_narrowing(reference, config, frozen)
        check_signatures(reference, files, config)
        selected = {scope.path(key) for key in config["targets"]}
        return all(files[name] == reference[name] for name in MODULES - selected) and (
            scope.unchanged_outside(reference, files, config)
        )
    except (KeyError, ValueError):
        return False


def require_original(files, config):
    check(
        matches(files, config) and digest(files) == PROJECT_SHA,
        "GH1000 ALNS V2 实验须从登记原版开始",
    )


def check_replacement(files: dict[str, str], changes: dict[str, str]) -> None:
    """Independent designs may not implicitly inherit a hidden helper module."""
    entry = "algorithm.py"
    key = entry + "#module"
    check(
        key in changes
        and ast.dump(ast.parse(changes[key])) != ast.dump(ast.parse(files[entry]))
    )
    for source in changes.values():
        for node in ast.walk(ast.parse(source)):
            names = ()
            if isinstance(node, ast.Import):
                names = (alias.name for alias in node.names)
            elif isinstance(node, ast.ImportFrom):
                names = (node.module,)
            for name in names:
                if f"{name}.py" in MODULES:
                    check(f"{name}.py#module" in changes)


def validate(files):
    from . import gh_e_runner

    return gh_e_runner.validate(files)


def check_environment():
    from . import gh_e_runner

    gh_e_runner.check_environment()


def proposal_context(files, baseline, config=None):
    editable = "Editable modules are algorithm.py, operators.py and policy.py."
    if config is not None and set(config["targets"]) != FULL_TARGETS:
        editable = "Only the explicitly selected regions are editable."
    return {
        "interfaces": {
            "interfaces.py": timed_text(files["interfaces.py"], config or {})
        },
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
            f"and {spec(config or {})['seconds']} seconds per instance including initialization. Do not exceed "
            "the case vehicle cap. Publish physical feasible routes throughout "
            "search so the trusted runner can retain the best compliant route. "
            + editable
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


def _timing(limit):
    return {} if limit == SPEC["seconds"] else {"seconds": limit}


def _duration(limit):
    return {} if limit == SPEC["seconds"] else {"solverSeconds": limit}


def _measure(cases, files, base=None, *, phase, deadline=None, limit=SPEC["seconds"]):
    from . import gh_e_runner

    start = monotonic()
    # Expose only the modules the runner needs, including for final assessment.
    source = {name: files[name] for name in MODULES}

    def solve(case, cap):
        return gh_e_runner.solve(
            case, source, vehicle_cap=cap, deadline=deadline, **_timing(limit)
        )

    with ThreadPoolExecutor(max_workers=SPEC["workers"]) as pool:
        rows = list(pool.map(cancellation.inherit(solve), cases, _caps(base)))
    return gh_b._result(
        rows,
        round(monotonic() - start, 6),
        base,
        phase=phase,
        judge=_judge(),
        direction="min",
    ) | _duration(limit)


def _replay(cases, saved, base=None, *, phase, limit=SPEC["seconds"]):
    from . import gh_e_runner

    try:
        artifacts = saved["artifacts"]
        seconds = artifacts["stages"][0]["seconds"]
        check(type(seconds) in (float, int) and isfinite(seconds) and seconds >= 0)
        rows = [
            gh_e_runner.replay_row(case, row, vehicle_cap=cap, **_timing(limit))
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
        ) | _duration(limit)
        check(digest(result) == digest(saved), "ALNS V2 记录与路线复核不符")
        return result
    except (IndexError, KeyError, TypeError, OverflowError) as exc:
        raise ValueError("ALNS V2 阶段或实例证据不完整") from exc


def baseline(files, config):
    require_original(files, config)
    validate(files)
    return _measure(
        gh_b._cases(files, config), files, phase="full", limit=spec(config)["seconds"]
    ) | {
        "baselineSource": BASELINE_SOURCE,
    }


def _replay_baseline(cases, saved, limit=SPEC["seconds"]):
    check(
        isinstance(saved, dict) and saved.get("baselineSource") == BASELINE_SOURCE,
        "ALNS V2 原版基线回执缺失",
    )
    result = _replay(
        cases,
        {k: v for k, v in saved.items() if k != "baselineSource"},
        phase="full",
        limit=limit,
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
            and baseline.get("valid") is True
            and baseline.get("solverSeconds", SPEC["seconds"])
            == spec(config)["seconds"],
            "ALNS V2 原版基线无效",
        )
    else:
        baseline = _replay_baseline(cases, baseline, spec(config)["seconds"])
    return _measure(
        cases,
        files,
        baseline,
        phase="full",
        deadline=deadline,
        limit=spec(config)["seconds"],
    )


def replay(files, config, saved, *, baseline=None):
    check(matches(files, config), "ALNS V2 项目与登记不符")
    cases = gh_b._cases(files, config)
    if baseline is not None:
        return _replay(
            cases, saved, baseline, phase="full", limit=spec(config)["seconds"]
        )
    require_original(files, config)
    return _replay_baseline(cases, saved, spec(config)["seconds"])


def assess(files, config, winner, saved=None):
    require_original(files, config)
    check(matches(winner, config), "ALNS V2 冻结版本与登记不符")

    def measure_holdout(cases, candidate, base=None, *, phase):
        return _measure(
            cases,
            files if candidate is None else candidate,
            base,
            phase=phase,
            limit=spec(config)["seconds"],
        )

    return gh_b._assess(
        gh_b._cases(files, config, test=True),
        winner,
        saved,
        measure=measure_holdout,
        replay=lambda *args, **kwargs: _replay(
            *args, **kwargs, limit=spec(config)["seconds"]
        ),
        direction="min",
    )
