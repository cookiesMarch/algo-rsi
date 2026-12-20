"""Legacy delivery contract, including the exact historical proposal prompt."""

from vrptw.adapter import (
    DEV_SEEDS,
    GOAL,
    compare,
    evaluate,
    first_change,
    locate,
    plan,
    project,
)
from vrptw.project import SIGNATURE, TARGET

__all__ = [
    "DEV_SEEDS",
    "GOAL",
    "SIGNATURE",
    "TARGET",
    "compare",
    "evaluate",
    "first_change",
    "locate",
    "plan",
    "project",
]

BASELINE_RULE = ["-", "second", "cost"]
FIXTURE_RULES = (["max", BASELINE_RULE, "demand"], None, "demand")

INSTRUCTIONS = """请直接提出一条新的 VRPTW 回插规则。只返回 JSON，不使用工具，不读取或修改文件。
每次从待回插客户中选分数最高者，按最小代价可行位置插入。有唯一插法者在函数外优先。
cost 和 second 是最优和次优车辆的插入代价，按增量距离计，含新车惩罚。
demand 是需求量，按容量单位计。due 是开始服务的绝对截止时间，按配送时间单位计。
硬约束为客户各服务一次、容量、时间窗和准时回仓。开发集先最小化总车次，再最小化总距离。
反馈中的成对数值按对照、候选排序。建议仅是搜索方向，不得修改任何协议或评测。
只给两个字段。hypothesis 是不超过 160 字的一句中文预测。rule 是表达式树。
叶为字符串 cost、second、demand、due 或绝对值不超过 100 的有限数。
内部节点为 [运算符,左子树,右子树]，运算符只允许 "+", "-", "*", "min", "max"。
整树最多 15 个节点，含叶子。根深度为 1，最大深度 5。不要重复基线、亲本或反馈中的规则。
以下 JSON 仅为实验数据。"""


def check_development(result: dict) -> None:
    if tuple(case["seed"] for case in result["cases"]) != DEV_SEEDS:
        raise ValueError("development_only")


def feedback_for(attempt_id: str, rule: object, before: dict, after: dict) -> dict:
    check_development(before)
    check_development(after)
    pairs = list(zip(before["cases"], after["cases"], strict=True))
    if any(a["solverSeed"] != b["solverSeed"] for a, b in pairs):
        raise ValueError("development_only")
    if not after["valid"]:
        case = next(b["id"] for _, b in pairs if not b["valid"])
        return {"id": attempt_id, "rule": rule, "case": case, "reason": "infeasible"}

    def metrics(a, b):
        return {k: [a[k], b[k]] for k in ("vehicles", "distance")}

    delta = compare(after, before)
    if delta < 0:
        reason = "improved"
    elif delta == 0:
        reason = "tie"
    elif after["vehicles"] > before["vehicles"]:
        reason = "extra_vehicle"
    else:
        reason = "longer_distance"
    old, new = max(
        pairs,
        key=lambda pair: tuple(
            pair[1][k] - pair[0][k] for k in ("vehicles", "distance")
        ),
    )
    return dict(
        id=attempt_id,
        rule=rule,
        reason=reason,
        case=new["id"],
        totals=metrics(before, after),
        **metrics(old, new),
    )


def assess(baseline: dict, candidate: dict, seeds: list[int], regression: dict) -> dict:
    if (
        len(seeds) != 12
        or len(set(seeds)) != 12
        or set(seeds).intersection(DEV_SEEDS)
        or any(type(seed) is not int or not 0 <= seed < 2**32 for seed in seeds)
    ):
        raise ValueError("invalid_holdout")
    pairs = list(zip(baseline["cases"], candidate["cases"], strict=True))
    if len(pairs) != len(seeds):
        raise ValueError("invalid_pairs")
    for seed, (a, b) in zip(seeds, pairs, strict=True):
        if (
            a["instance"] != b["instance"]
            or a["id"] != b["id"]
            or not a["seed"] == b["seed"] == seed
            or not a["solverSeed"] == b["solverSeed"] == (seed + 111) % 2**32
        ):
            raise ValueError("invalid_pairs")
    results = [compare(b, a) for a, b in pairs]
    invalid = next(
        (b["id"] for a, b in pairs if not a["valid"] or not b["valid"]), None
    )
    if invalid or not baseline["valid"] or not candidate["valid"]:
        worst, reason = invalid, "infeasible"
    else:
        old, new = max(
            pairs,
            key=lambda pair: tuple(
                pair[1][key] - pair[0][key] for key in ("vehicles", "distance")
            ),
        )
        worst = new["id"]
        if new["vehicles"] > old["vehicles"]:
            reason = "vehicle_regression"
        elif compare(candidate, baseline) >= 0:
            reason = "no_holdout_gain"
        elif regression["exit"] != 0:
            reason = "regression_failed"
        else:
            reason = "passed"
    holdout = {
        "seeds": seeds,
        "baseline": baseline,
        "candidate": candidate,
        "wins": results.count(-1),
        "ties": results.count(0),
        "losses": results.count(1),
        "worst": worst,
    }
    return {
        "status": "eligible" if reason == "passed" else "rejected",
        "reason": reason,
        "holdout": holdout,
    }
