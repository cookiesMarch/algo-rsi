"""Bounded, incremental instance evaluation for the registered GH400 project."""

import json
import subprocess
from concurrent.futures import ThreadPoolExecutor
from math import isfinite
from pathlib import Path
from time import monotonic

from algo_rsi import cancellation, concurrency
from algo_rsi.custom.worker import fitness
from algo_rsi.experiment.records import digest, save
from algo_rsi.projects import gh_host, scope, worker
from algo_rsi.projects.scope import check

ROOT = Path(__file__).resolve().parents[2] / "examples/gh400-study"
PHASES = ("screen", "subset", "full")
SPEC = {
    "kind": "greedy",
    "seed": 42,
    "seconds": 3,
    "workers": 3,
    "stages": [1, 3, 6],
    "maxPercent": [110, 105],
    "version": 1,
}


def registered(files, cfg):
    if (
        cfg["evaluator"] != "judge.py:evaluate"
        or files.get("judge.py") != (ROOT / "judge.py").read_text()
    ):
        return False
    reference = scope.manifest({"rsi.json": (ROOT / "rsi.json").read_text()})
    for key in ("entry", "direction", "development", "test", "guards", "searchGuards"):
        check(
            cfg.get(key) == reference[key],
            "GH400 需固定数据与入口，搜索和独立复评均须逐例限制车次",
        )
    check(scope.solve_limit(cfg) == SPEC["seconds"] and not cfg.get("environment"))
    check(all(scope.path(k) == "greedy.py" for k in cfg["targets"]))
    for key in ("development", "test"):
        name = cfg[key]
        check(files[name] == (ROOT / name).read_text(), "GH400 实例与登记版本不符")
    return True


def cases(files, cfg, test=False):
    rows = json.loads(files[cfg["test" if test else "development"]])
    check(len(rows) == (12 if test else 6))
    check(len({row["name"] for row in rows}) == len(rows))
    return rows


ERRORS = {
    "timeout": "求解器超时",
    "memory": "内存限制或资源监测失败",
    "execution": "求解器执行失败，请检查算法与运行环境",
    "format": "求解器返回类型错误或结果过大",
}


def _row(case, observed):
    if "error" in observed:
        check(
            observed["error"] in ERRORS
            and observed["routes"] == []
            and observed["elapsed_ns"] == 0
        )
        return {
            "name": case["name"],
            "valid": False,
            "distance": None,
            "vehicles": None,
            "feedback": ERRORS[observed["error"]],
            **observed,
        }
    result = gh_host.verify(case["raw"], observed, SPEC["seconds"])
    return {
        "name": case["name"],
        "valid": result["valid"],
        "distance": result["score"],
        "vehicles": result["metrics"].get("vehicles"),
        "feedback": result["feedback"],
        **observed,
    }


def _run(case, source):
    start = monotonic()
    try:
        observed = gh_host.solve("greedy", source, case["raw"], SPEC["seconds"])
        routes = observed["routes"]
        if not isinstance(routes, list) or len(json.dumps(routes)) > 16384:
            observed.update(routes=[], elapsed_ns=0, error="format")
    except (
        ValueError,
        RuntimeError,
        OSError,
        subprocess.SubprocessError,
        OverflowError,
    ) as exc:
        code = "execution"
        if "超时" in str(exc) or isinstance(exc, subprocess.TimeoutExpired):
            code = "timeout"
        elif "内存" in str(exc):
            code = "memory"
        observed = {
            "error": code,
            "routes": [],
            "elapsed_ns": 0,
            "runtime_ns": int((monotonic() - start) * 1e9),
        }
    return _row(case, observed)


def _replay_row(case, row):
    observed = {k: row[k] for k in ("routes", "elapsed_ns", "runtime_ns")}
    if "error" in row:
        observed["error"] = row["error"]
    check(type(observed["runtime_ns"]) is int and observed["runtime_ns"] >= 0)
    check(type(observed["elapsed_ns"]) is int and observed["elapsed_ns"] >= 0)
    checked = _row(case, observed)
    check(digest(checked) == digest(row), "逐例复核与记录不符")
    return checked


def _distance(rows):
    return sum(round(r["distance"] * 10) for r in rows)


def _decision(rows, base, index):
    failures = []
    for i, row in enumerate(rows):
        if not row["valid"]:
            status = "execution_error" if "error" in row else "invalid"
            return status, row["name"] + " · " + row["feedback"], []
        if base:
            before = base[i]
            check(row["name"] == before["name"] and before["valid"])
            if row["vehicles"] > before["vehicles"]:
                failures.append(
                    {
                        "name": "vehicles",
                        "instance": row["name"],
                        "direction": "min",
                        "baseline": before["vehicles"],
                        "value": row["vehicles"],
                    }
                )
    if failures:
        f = failures[0]
        return (
            "guard",
            f"{f['instance']} 车次超限 · {f['baseline']} → {f['value']}",
            failures,
        )
    if base and index is not None and index < 2:
        cap = SPEC["maxPercent"][index]
        if _distance(rows) * 100 > _distance(base[: len(rows)]) * cap:
            return "performance", f"性能筛退 · 前 {len(rows)} 例距离超过原版 {cap}%", []
    return "passed", f"{len(rows)} 例通过", []


def measure(
    data, source, *, baseline=None, stage=None, previous=None, saved=None, test=False
):
    """Run only the newly admitted instances. Saved observations never rerun a solver."""
    base = baseline["artifacts"]["instances"] if baseline else []
    check(not baseline or baseline["valid"] and len(base) == len(data))
    limit = len(data) if stage is None else SPEC["stages"][stage]
    phase = ("holdout" if test else "full") if stage is None else PHASES[stage]
    rows = previous["artifacts"]["instances"].copy() if previous else []
    stages = previous["artifacts"]["stages"].copy() if previous else []
    check(len(stages) == (stage or 0) and all(s["status"] == "passed" for s in stages))
    check(len(rows) == (SPEC["stages"][stage - 1] if stage else 0))
    pending = data[len(rows) : limit]
    check(len(rows) + len(pending) == limit)
    if saved is not None:
        info = saved["artifacts"]
        seconds = info["stages"][len(stages)]["seconds"]
        check(type(seconds) in (float, int) and isfinite(seconds) and seconds >= 0)
        for case in pending:
            row = _replay_row(case, info["instances"][len(rows)])
            check(row["runtime_ns"] <= (seconds + 1e-6) * 1e9, "实例耗时超过阶段耗时")
            rows.append(row)
    else:
        start = monotonic()
        with ThreadPoolExecutor(max_workers=SPEC["workers"]) as pool:
            rows.extend(
                pool.map(cancellation.inherit(lambda case: _run(case, source)), pending)
            )
        seconds = round(monotonic() - start, 6)
    status, reason, failures = _decision(rows, base, stage)
    stages.append(
        {
            "phase": phase,
            "seconds": seconds,
            "count": len(rows),
            "status": status,
            "reason": reason,
        }
    )
    valid = status == "passed" and len(rows) == len(data)
    observed = all(r["valid"] for r in rows)
    distance = _distance(rows) / 10 if observed else None
    metrics = (
        {"distance": distance, "vehicles": sum(r["vehicles"] for r in rows)}
        if observed
        else {}
    )
    evidence = {"stages": stages, "instances": rows, "complete": len(rows) == len(data)}
    if valid:
        evidence["feasibility"] = {
            "checked": True,
            "passed": True,
            "checks": [
                "客户唯一覆盖",
                "容量",
                "服务开始时间窗",
                "按时回仓",
                "时限",
                "车辆数",
                *(["逐例车辆上限"] if base else []),
            ],
        }
    result = {
        "valid": valid,
        "score": distance if valid else None,
        "direction": "min",
        "metrics": metrics,
        "feedback": reason,
        "artifacts": evidence,
    }
    if failures:
        result["searchGuard"] = {"observedScore": distance, "failures": failures}
    return result


def replay(data, saved, *, baseline=None, cascade=False, test=False):
    check(isinstance(saved, dict), "缺少实测记录")
    try:
        previous = None
        for stage in range(3) if cascade else [None]:
            previous = measure(
                data,
                None,
                baseline=baseline,
                stage=stage,
                previous=previous,
                saved=saved,
                test=test,
            )
            if previous["artifacts"]["stages"][-1]["status"] != "passed":
                break
        check(digest(previous) == digest(saved), "阶段、范围或成绩与实测记录不符")
        return previous
    except (IndexError, KeyError, TypeError, OverflowError) as exc:
        raise ValueError("阶段或实例证据不完整") from exc


def assess(files, cfg, winner, saved=None):
    data = cases(files, cfg, test=True)
    if saved is None:
        base = measure(data, files["greedy.py"], test=True)
    else:
        check(isinstance(saved, dict) and "baseline" in saved and "candidate" in saved)
        base = replay(data, saved["baseline"], test=True)
    if not base["valid"]:
        child = {
            "valid": False,
            "score": None,
            "metrics": {},
            "direction": "min",
            "feedback": "缺少有效独立基线，未评测冻结版本",
            "artifacts": {},
        }
    elif saved is None:
        child = measure(data, winner["greedy.py"], baseline=base, test=True)
    else:
        child = replay(data, saved["candidate"], baseline=base, test=True)
    if not base["valid"] or not child["valid"]:
        reason = "独立测试未通过 · " + (child if base["valid"] else base)["feedback"]
    elif child["score"] >= base["score"]:
        reason = "独立测试集总距离未严格改善"
    else:
        reason = ""
    return {
        "baseline": base,
        "candidate": child,
        "passed": not reason,
        "reason": reason or "独立测试集总距离改善，逐例车次未增加",
    }


def feedback(result):
    # Only compact, host-derived development metrics, never routes or judge output.
    evidence = result["artifacts"]
    phase = evidence["stages"][-1]
    return {
        "phase": phase["phase"],
        "status": phase["status"],
        "assessed": phase["count"],
        "errors": [row["error"] for row in evidence["instances"] if "error" in row],
        "vehicles": [row["vehicles"] for row in evidence["instances"]],
        "distance": [row["distance"] for row in evidence["instances"]],
    }


def stage(program_path, folder, index):
    grant, parent, files = worker.context(folder)
    cfg = grant["config"]
    path = folder / grant["id"]
    receipt = json.loads((path / "receipt.json").read_bytes())
    child = scope.apply(parent, cfg, receipt["response"]["changes"])
    check(
        Path(program_path).read_bytes()
        == worker.pack(scope.preview(child, cfg)).encode()
    )
    journal = path / "evaluation.json"
    previous = json.loads(journal.read_bytes()) if index else None
    with (
        cancellation.watch(grant),
        concurrency.slot(
            grant.get("resourceRoot"), "solves", cancelled=cancellation.requested
        ),
    ):
        try:
            cancellation.check()
            result = measure(
                cases(files, cfg),
                child["greedy.py"],
                baseline=grant["developmentBaseline"],
                stage=index,
                previous=previous,
            )
        except cancellation.Stopped:
            save(path / "cancelled.json", True)
            return {"combined_score": 0, "valid": 0}
    save(journal, result)
    if result["valid"]:
        return fitness(result["score"], "min")
    # OpenEvolve returns intermediate metrics after a threshold miss or exception.
    # Never set valid until all instances have passed the frozen contracts.
    passed = result["artifacts"]["stages"][-1]["status"] == "passed"
    return {"combined_score": float(passed), "valid": 0}


def evaluator(folder):
    # OpenEvolve 0.4.1 does not forward evaluator_args to stage callbacks.
    path = folder / "stages.py"
    path.write_text(
        "from pathlib import Path\nfrom algo_rsi.projects.batch import stage\n"
        "def evaluate(path, *, directory): raise RuntimeError('cascade required')\n"
        + "".join(
            f"def evaluate_stage{i + 1}(path): return stage(path, Path(__file__).parent, {i})\n"
            for i in range(3)
        )
    )
    return str(path)
