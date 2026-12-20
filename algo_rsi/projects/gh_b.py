"""Frozen GH1000 PyVRP B scoring and route replay."""

import json
import subprocess
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from functools import cache
from hashlib import sha256
from importlib import import_module
from math import isfinite
from pathlib import Path
from time import monotonic
from typing import Any

from algo_rsi import cancellation
from algo_rsi.experiment.records import digest
from algo_rsi.projects import batch, scope
from algo_rsi.projects.scope import check

ROOT = Path(__file__).resolve().parents[2] / "examples/gh1000-b"
SPEC = {
    "kind": "pyvrp",
    "seed": 42,
    "seconds": 5,
    "workers": 6,
    "stages": [6],
    "version": 1,
}
PROJECT_SHA = "200c7d3d3d0e819b18d7c13e822f3c549ec244be85ef5c89d6a6e58b3132ed94"
DEVELOPMENT_TREE_SHA = (
    "817a4ea61a999f303b81f16acf963c0184b92aad4416d2f2abc28732352183c8"
)
JUDGE_SHA = "fab6a1ef10710103e4567b457410287a8f2117c062bf4427a5d50692f525d594"
TEST_SHA = "0cffb416dbf58248033b1cd1ad87b7ec1aa0314d0fa562f41ac132af01a13ea7"
BASELINE_SHA = "accff98e8e0fec16df1f2461ae1f4db02c4cc95adbef5775033baafba5ba58f1"
_LOCKED_CONFIG = (
    "title",
    "description",
    "goal",
    "entry",
    "evaluator",
    "direction",
    "development",
    "test",
    "targets",
    "guards",
    "searchGuards",
)
_OBSERVATION = {
    "seed",
    "iterations",
    "trace",
    "routes",
    "elapsed_ns",
    "fixed_iterations",
}


@cache
def _reference():
    # Search workers need to recognize the public development files without
    # opening the registered holdout on disk.
    files = {
        path.name: path.read_bytes().decode()
        for path in ROOT.iterdir()
        if path.name != "test.json" and path.suffix.lower() in scope.EXTENSIONS
    }
    check(digest(files) == DEVELOPMENT_TREE_SHA, "GH1000 实验 B 的登记项目摘要不符")
    return files, scope.manifest(files)


def _matches(
    files,
    cfg,
    *,
    development_only=False,
    reference=None,
    direction="max",
    judge_sha=JUDGE_SHA,
):
    # Generic projects must remain usable independently of the bundled study.
    if (
        cfg.get("direction") != direction
        or cfg.get("entry") != "solver.py:solve"
        or cfg.get("evaluator") != "judge.py:evaluate"
        or "policy.py" not in files
        or sha256(files.get("judge.py", "").encode()).hexdigest() != judge_sha
    ):
        return False
    reference, config = (reference or _reference)()
    if (
        any(cfg.get(key) != config[key] for key in _LOCKED_CONFIG)
        or type(cfg.get("solverSeconds", SPEC["seconds"])) is not int
        or cfg.get("solverSeconds", SPEC["seconds"]) != SPEC["seconds"]
        or "environment" in cfg
    ):
        return False
    test_name = config["test"]
    known_names = reference.keys() | {test_name}
    if test_name in files and sha256(files[test_name].encode()).hexdigest() != TEST_SHA:
        return False
    if development_only:
        required = {"dev.json", "solver.py", "policy.py", "judge.py"}
        if not required <= files.keys() <= known_names:
            return False
    elif files.keys() != known_names:
        return False
    if any(
        source != reference[name]
        for name, source in files.items()
        if name not in ("policy.py", test_name)
    ):
        return False
    if files["policy.py"] == reference["policy.py"]:
        return True
    # Rebuild from the registered skeleton. A valid set of region names alone
    # does not prove the bytes outside the selected blocks are unchanged.
    try:
        original = scope.preview(reference, config)
        edits = {
            key: body
            for key, body in scope.preview(files, config).items()
            if body != original[key]
        }
        return (
            bool(edits)
            and scope.apply(reference, config, edits)["policy.py"] == files["policy.py"]
        )
    except (LookupError, ValueError, RecursionError):
        return False


def matches(files: dict[str, str], cfg: dict[str, Any]) -> bool:
    """Recognize only the complete, registered tree and permitted policy edits."""
    return _matches(files, cfg)


def _cases(files, cfg, *, test=False):
    rows = json.loads(files[cfg["test" if test else "development"]])
    check(len(rows) == 6 and len({row["name"] for row in rows}) == 6)
    return rows


@cache
def _judge():
    _reference()
    return import_module("examples.gh1000-b.judge")


def _invalid(case, message, runtime_ns, error=None):
    row = {
        "name": case["name"],
        "valid": False,
        "distance": None,
        "vehicles": None,
        "feedback": message,
        "routes": [],
        "elapsed_ns": 0,
        "runtime_ns": runtime_ns,
    }
    if error:
        row["error"] = error
    return row


def _row(case, observed, *, judge=None, expected_seed=SPEC["seed"]):
    check(observed.keys() == _OBSERVATION, "GH1000 求解器回执字段不符")
    elapsed = observed["elapsed_ns"]
    check(
        type(observed["seed"]) is int
        and observed["seed"] == expected_seed
        and observed["fixed_iterations"] is None
        and type(elapsed) is int
        and 0 <= elapsed <= (SPEC["seconds"] + 1) * 10**9
        and type(observed["iterations"]) is int
        and observed["iterations"] >= 0,
        "GH1000 限时回执无效",
    )
    try:
        trace = observed["trace"]
        check(
            isinstance(trace, list)
            and all(
                isinstance(item, list)
                and len(item) == 3
                and all(type(value) is int for value in item)
                and 0 <= item[0] <= elapsed
                and 1 <= item[2] <= 1000
                for item in trace
            )
            and isinstance(observed["routes"], list)
            and all(isinstance(route, list) for route in observed["routes"]),
            "轨迹或路线格式错误",
        )
        verified = (judge or _judge()).check(case, observed)
    except (ValueError, TypeError, IndexError) as exc:
        return _invalid(case, str(exc), elapsed) | {"observation": observed}
    return {
        "name": verified["name"],
        "valid": True,
        "distance": verified["distance"],
        "vehicles": verified["vehicles"],
        "feedback": "路线、容量、时间窗与截止时限复算通过",
        "routes": observed["routes"],
        "elapsed_ns": verified["found_ns"],
        "runtime_ns": elapsed,
        "observation": {
            key: value for key, value in observed.items() if key != "routes"
        },
    }


def _error(case, code, runtime_ns):
    check(
        code in batch.ERRORS and type(runtime_ns) is int and runtime_ns >= 0,
        "GH1000 错误回执无效",
    )
    return _invalid(case, batch.ERRORS[code], runtime_ns, code)


def _run(case, source, deadline=None, *, runner=None, judge=None):
    from algo_rsi.projects import gh_native

    solve = runner or gh_native.solve
    start = monotonic()
    try:
        observed = (
            solve(case, source)
            if deadline is None
            else solve(case, source, deadline=deadline)
        )
        return _row(case, observed, judge=judge)
    except gh_native.RunnerUnavailable:
        raise
    except (
        ValueError,
        TypeError,
        KeyError,
        RuntimeError,
        OSError,
        subprocess.SubprocessError,
        OverflowError,
    ) as exc:
        code = "execution"
        if isinstance(exc, (subprocess.TimeoutExpired, TimeoutError)) or "超时" in str(
            exc
        ):
            code = "timeout"
        elif "内存" in str(exc):
            code = "memory"
        return _error(case, code, int((monotonic() - start) * 1e9))


def _replay_row(case, row, *, judge=None):
    if "error" in row:
        result = _error(case, row["error"], row["runtime_ns"])
    else:
        observation = row["observation"]
        result = _row(case, {"routes": row["routes"]} | observation, judge=judge)
    check(digest(row) == digest(result), "GH1000 逐例复核与记录不符")
    return result


def _result(rows, seconds, base=None, *, phase="full", judge=None, direction="max"):
    check(len(rows) == 6)
    failures = []
    comparison = None
    if all(row["valid"] for row in rows):
        reference = base["artifacts"]["instances"] if base else rows
        comparison = (judge or _judge()).compare(
            [row | {"seed": row["observation"]["seed"]} for row in reference],
            [row | {"seed": row["observation"]["seed"]} for row in rows],
        )
        failures = [
            {
                "name": "vehicles",
                "instance": row["name"],
                "direction": "min",
                "baseline": before["vehicles"],
                "value": row["vehicles"],
            }
            for before, row in zip(reference, rows, strict=True)
            if row["name"] in comparison["vehicleBreaches"]
        ]
    invalid = next((row for row in rows if not row["valid"]), None)
    if invalid:
        status = "execution_error" if "error" in invalid else "invalid"
        reason = invalid["name"] + " · " + invalid["feedback"]
    elif failures:
        first = failures[0]
        status = "guard"
        reason = (
            f"{first['instance']} 车次超限 · {first['baseline']} → {first['value']}"
        )
    else:
        status, reason = "passed", "六例路线复算通过"

    artifacts = {
        "stages": [
            {
                "phase": phase,
                "seconds": seconds,
                "count": len(rows),
                "status": status,
                "reason": reason,
            }
        ],
        "instances": rows,
        "complete": True,
        "feasibility": {
            "checked": invalid is None or "error" not in invalid,
            "passed": status == "passed",
            "checks": [
                "客户唯一覆盖",
                "容量",
                "服务开始时间窗",
                "按时回仓",
                "时限",
                "车辆数",
                *(["逐例车次不得增加"] if base else []),
            ],
        },
    }
    metrics = {}
    if comparison:
        artifacts["comparison"] = comparison
        for i, row in enumerate(rows, 1):
            metrics[f"vehicles{i}"] = row["vehicles"]
        metrics["vehicles"] = sum(row["vehicles"] for row in rows)
        metrics["distance"] = (
            comparison["distance"]
            if direction == "min"
            else sum(round(row["distance"] * 10) for row in rows) / 10
        )
    observed_score = None
    if comparison:
        observed_score = (
            metrics["distance"] if direction == "min" else comparison["meanGainPct"]
        )
    result = {
        "valid": status == "passed",
        "score": observed_score if status == "passed" else None,
        "direction": direction,
        "metrics": metrics,
        "feedback": reason,
        "artifacts": artifacts,
    }
    if failures:
        result["searchGuard"] = {
            "observedScore": observed_score,
            "failures": failures,
        }
    return result


@cache
def _official():
    files, cfg = _reference()
    return _official_baseline(_cases(files, cfg))


def _official_baseline(cases, *, judge=None, direction="max"):
    # The proof predates scoring and was captured under six-way concurrency.
    # Its slowest recorded solver duration is available, but total wall time was not saved.
    raw = (ROOT.parent / "gh1000-official.json").read_bytes()
    check(sha256(raw).hexdigest() == BASELINE_SHA, "GH1000 原版基线证据摘要不符")
    proof = json.loads(raw)
    check(
        proof["seconds"] == SPEC["seconds"]
        and proof["seed"] == SPEC["seed"]
        and [row["name"] for row in cases] == proof["equivalent100"],
        "GH1000 原版基线配置不符",
    )
    rows = []
    for case, run in zip(cases, proof["baseline"], strict=True):
        observed = run["result"]
        row = _row(case, observed, judge=judge)
        check(
            row["valid"]
            and {
                "name": row["name"],
                "distance": row["distance"],
                "vehicles": row["vehicles"],
                "found_ns": row["elapsed_ns"],
                "seed": row["observation"]["seed"],
            }
            == run["check"],
            "原版路线证据复核不符",
        )
        rows.append(row)
    return _result(
        rows,
        max(row["runtime_ns"] for row in rows) / 1e9,
        judge=judge,
        direction=direction,
    ) | {
        "baselineSource": "official5s",
    }


def baseline(files: dict[str, str], cfg: dict[str, Any]) -> dict[str, Any]:
    check(matches(files, cfg), "GH1000 实验 B 与登记项目不符")
    check(digest(files) == PROJECT_SHA, "GH1000 需从登记的原版开始")
    # Callers store and may decorate their own result.
    return deepcopy(_official())


def _measure(
    cases,
    source,
    base=None,
    *,
    phase,
    deadline=None,
    run=None,
    judge=None,
    direction="max",
):
    start = monotonic()
    solve = run or _run
    with ThreadPoolExecutor(max_workers=SPEC["workers"]) as pool:
        rows = list(
            pool.map(
                cancellation.inherit(lambda case: solve(case, source, deadline)), cases
            )
        )
    return _result(
        rows,
        round(monotonic() - start, 6),
        base,
        phase=phase,
        judge=judge,
        direction=direction,
    )


def measure(
    files: dict[str, str], cfg: dict[str, Any], *, deadline: float | None = None
) -> dict[str, Any]:
    """Evaluate only the development set, with the frozen official baseline."""
    check(
        _matches(files, cfg, development_only=True),
        "GH1000 实验 B 与登记的开发项目不符",
    )
    return _measure(
        _cases(files, cfg),
        files["policy.py"],
        _official(),
        phase="full",
        deadline=deadline,
    )


def _replay(cases, saved, base=None, *, phase, judge=None, direction="max"):
    try:
        info = saved["artifacts"]
        seconds = info["stages"][0]["seconds"]
        check(type(seconds) in (float, int) and isfinite(seconds) and seconds >= 0)
        rows = [
            _replay_row(case, row, judge=judge)
            for case, row in zip(cases, info["instances"], strict=True)
        ]
        check(
            all(row["runtime_ns"] <= (seconds + 1e-6) * 1e9 for row in rows),
            "实例耗时超过阶段耗时",
        )
        result = _result(
            rows, seconds, base, phase=phase, judge=judge, direction=direction
        )
        check(digest(result) == digest(saved), "GH1000 阶段、范围或成绩与实测记录不符")
        return result
    except (IndexError, KeyError, TypeError, OverflowError) as exc:
        raise ValueError("GH1000 阶段或实例证据不完整") from exc


def replay(
    files: dict[str, str], cfg: dict[str, Any], saved: dict[str, Any]
) -> dict[str, Any]:
    """Check saved native observations without invoking the solver."""
    check(matches(files, cfg), "GH1000 实验 B 与登记项目不符")
    if isinstance(saved, dict) and saved.get("baselineSource") == "official5s":
        result = baseline(files, cfg)
        check(digest(result) == digest(saved), "GH1000 原版基线回执不符")
        return result
    return _replay(_cases(files, cfg), saved, _official(), phase="full")


def assess(
    files: dict[str, str],
    cfg: dict[str, Any],
    winner: dict[str, str],
    saved: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Open the frozen same-size holdout once for a paired final evaluation."""
    check(matches(files, cfg) and matches(winner, cfg), "GH1000 实验 B 与登记项目不符")
    return _assess(_cases(files, cfg, test=True), winner["policy.py"], saved)


def _assess(data, source, saved=None, *, measure=None, replay=None, direction="max"):
    measure = measure or _measure
    replay = replay or _replay
    if saved is None:
        base = measure(data, None, phase="holdout")
    else:
        check(isinstance(saved, dict) and {"baseline", "candidate"} <= saved.keys())
        base = replay(data, saved["baseline"], phase="holdout")
    if not base["valid"]:
        child = {
            "valid": False,
            "score": None,
            "metrics": {},
            "direction": direction,
            "feedback": "缺少有效独立基线，未评测冻结版本",
            "artifacts": {},
        }
    elif saved is None:
        child = measure(data, source, base, phase="holdout")
    else:
        child = replay(data, saved["candidate"], base, phase="holdout")
    if not base["valid"] or not child["valid"]:
        reason = "独立测试未通过 · " + (child if base["valid"] else base)["feedback"]
    elif direction == "min" and child["score"] >= base["score"]:
        reason = "独立测试集总距离未严格降低"
    elif direction == "max" and child["score"] <= base["score"]:
        reason = "独立测试集平均相对距离未严格改善"
    else:
        reason = ""
    result = {
        "baseline": base,
        "candidate": child,
        "passed": not reason,
        "reason": reason
        or (
            "独立测试集总距离降低，逐例车次未增加"
            if direction == "min"
            else "独立测试集平均相对距离改善，逐例车次未增加"
        ),
    }
    if saved is not None:
        check(digest(result) == digest(saved), "GH1000 独立复评回执不符")
    return result


def feedback(result: dict[str, Any]) -> dict[str, Any]:
    """Send development metrics only. Keep inputs, routes and observations local."""
    return batch.feedback(result)
