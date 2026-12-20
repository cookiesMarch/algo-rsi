"""Public scenario contract for the experiment controller."""

import re
from collections.abc import Iterable
from unicodedata import normalize

from .instances import CAPACITY, CUSTOMERS, instance
from .judge import probe, score
from .project import locate, project
from .solver import REMOVE, ROUNDS, solve

__all__ = [
    "DEV_SEEDS",
    "GOAL",
    "compare",
    "evaluate",
    "first_change",
    "locate",
    "plan",
    "project",
    "score",
]

DEV_SEEDS = tuple(range(2026121901, 2026121907))


def evaluate(seeds: Iterable[int]) -> dict:
    seeds = list(seeds)
    if not seeds or any(type(s) is not int or not 0 <= s < 2**32 for s in seeds):
        raise ValueError("实例种子须为非空的无符号 32 位整数列表")
    if len(set(seeds)) != len(seeds):
        raise ValueError("实例种子不能重复")
    cases = []
    for seed in seeds:
        data = instance(seed)
        solver_seed = (seed + 111) % 2**32
        run = solve(data, solver_seed)
        judgment = score(data, run["routes"])
        case_id = (
            f"dev-{DEV_SEEDS.index(seed) + 1:02d}"
            if seed in DEV_SEEDS
            else f"case-{seed}"
        )
        cases.append(
            dict(
                id=case_id,
                seed=seed,
                solverSeed=solver_seed,
                instance=data,
                **run,
                **judgment,
            )
        )
    valid = all(case["valid"] for case in cases)
    return {
        "valid": valid,
        "vehicles": sum(c["vehicles"] for c in cases) if valid else None,
        "distance": sum(c["distance"] for c in cases) if valid else None,
        "calls": sum(c["calls"] for c in cases),
        "cases": cases,
    }


GOAL = "准时送完，先少用车，再少跑路"
_SUPPORTED = re.compile(
    r"(?:(?:满足|遵守)(?:车辆)?容量(?:和|与)时间窗,(?:客户全部送达|所有客户恰好服务一次|不漏送不重复)"
    r"|准时送完|按时送达所有客户),先(?:减少车辆数?|最小化车辆数|减少车次|少用车),"
    r"再(?:缩短里程|最小化总里程|减少总里程|减少总距离|少跑路)"
)


def plan(goal: str, *, check_depot: bool = True) -> dict:
    text = normalize("NFKC", goal) if isinstance(goal, str) else ""
    errors = []
    if not _SUPPORTED.fullmatch("".join(text.split()).rstrip("。. ")):
        errors.append(f"目标不明确，请确认是否为「{GOAL}」")
    probes = probe(check_depot=check_depot)
    errors.extend(f"{p['name']}自检失败" for p in probes if not p["passed"])
    return {
        "scenario": "vrptw",
        "goal": goal,
        "valid": not errors,
        "errors": errors,
        "probes": probes,
        "checkDepot": check_depot,
        "constraints": [
            "每个客户恰好服务一次",
            f"每车载重不超过 {CAPACITY}",
            "可等待，须在客户时间窗内开始服务",
            "车辆从 0 时刻出仓，在截止前或准点回仓",
        ],
        "metrics": [
            {"key": "vehicles", "label": "总车次", "direction": "min"},
            {
                "key": "distance",
                "label": "总距离",
                "direction": "min",
                "tolerance": 1e-7,
            },
        ],
        "budget": {
            "development": len(DEV_SEEDS),
            "holdout": 12,
            "customers": CUSTOMERS,
            "destroy": "related",
            "remove": REMOVE,
            "rounds": ROUNDS,
        },
        "dataVersion": "clustered-sweep-1",
        "judgeVersion": "vrptw-1",
        "developmentSeeds": list(DEV_SEEDS),
        "travelMetric": "欧氏距离，行驶时间等于距离",
    }


def compare(a: dict, b: dict) -> int:
    """Negative iff a strictly wins. Keep the incumbent on a zero result."""
    if not a["valid"] or not b["valid"]:
        return int(b["valid"]) - int(a["valid"])
    if a["vehicles"] != b["vehicles"]:
        return -1 if a["vehicles"] < b["vehicles"] else 1
    delta = a["distance"] - b["distance"]
    if abs(delta) < 1e-7:
        return 0
    return -1 if delta < 0 else 1


def first_change(parent: dict, child: dict) -> dict | None:
    """Locate the first different insertion decision in the paired traces."""
    for old, new in zip(parent["cases"], child["cases"], strict=True):
        if (old["seed"], old["solverSeed"]) != (new["seed"], new["solverSeed"]):
            raise ValueError("实例或求解种子不匹配")
        for before, after in zip(old["trace"], new["trace"], strict=True):
            if any(before[k] != after[k] for k in ("customer", "vehicle", "index")):
                return {
                    "id": old["id"],
                    "round": before["round"],
                    "step": before["step"],
                    "before": before,
                    "after": after,
                }
    return None
