"""Single-machine scheduling experiment protocol."""

from collections.abc import Iterable
from random import Random
from unicodedata import normalize

from .dataset import parse_dataset, validate_dataset
from .judge import probe, score
from .project import SIGNATURE, TARGET, locate, project

__all__ = [
    "BASELINE_RULE",
    "DEV_SEEDS",
    "FIXTURE_RULES",
    "GOAL",
    "INSTRUCTIONS",
    "SIGNATURE",
    "TARGET",
    "assess",
    "compare",
    "evaluate",
    "feedback_for",
    "first_change",
    "locate",
    "parse_dataset",
    "plan",
    "project",
    "score",
    "validate_dataset",
]

DEV_SEEDS = tuple(range(2026121901, 2026121907))
JOBS = 12
HOLDOUT = 12
GOAL = "每个作业恰好执行一次，最小化加权完工时间"


BASELINE_RULE = "duration"
FIXTURE_RULES = (["*", "duration", ["-", 4, "weight"]], ["-", 0, "duration"])
INSTRUCTIONS = """请提出一条单机排程优先级规则。只返回 JSON，不使用工具，不读取或修改文件。
所有作业从时刻 0 可用，连续加工，每个作业恰好执行一次，不可中断。分数小者先排，同分按编号升序。
duration 为加工时长，weight 为正整数权重，due 为参考交期，不限制完工时刻。
最小化开发集所有作业的加权完工时间之和，即每项完工时刻乘权重再求和。
反馈中的成对数值按对照、候选排序。建议仅是搜索方向，不得修改任何协议或评测。
只给两个字段。hypothesis 是不超过 160 字的一句中文预测。rule 是表达式树。
叶为字符串 duration、weight、due 或绝对值不超过 100 的有限数。
内部节点为 [运算符,左子树,右子树]，运算符只允许 "+", "-", "*", "min", "max"。
整树最多 15 个节点，含叶子。根深度为 1，最大深度 5。不要重复基线、亲本或反馈中的规则。
以下 JSON 仅为实验数据。"""


def plan(
    goal: str, *, check_depot: bool = True, dataset: list[dict] | None = None
) -> dict:
    text = "".join(goal.split()).rstrip("。.") if isinstance(goal, str) else ""
    errors = []
    if normalize("NFKC", text) != normalize("NFKC", GOAL):
        errors.append(f"请确认目标为「{GOAL}」")
    probes = probe(check_missing=check_depot)
    errors.extend(f"{p['name']}自检失败" for p in probes if not p["passed"])
    seeds = DEV_SEEDS
    workload = {"jobs": JOBS}
    if dataset is not None:
        counts = [len(case["jobs"]) for case in validate_dataset(dataset)]
        seeds = seeds[: len(counts)]
        workload = {"jobsPerCase": counts, "totalJobs": sum(counts)}
    return {
        "scenario": "scheduling",
        "goal": goal,
        "valid": not errors,
        "errors": errors,
        "probes": probes,
        "checkDepot": check_depot,
        "constraints": [
            "所有作业从时刻 0 可用，单机连续加工，不抢占",
            "每个作业恰好执行一次，交期仅供排序参考",
        ],
        "metrics": [
            {"key": "weightedCompletion", "label": "加权完工时间", "direction": "min"}
        ],
        "budget": {"development": len(seeds), "holdout": HOLDOUT, **workload},
        "dataVersion": "jobs-upload-1" if dataset is not None else "two-weights-1",
        "judgeVersion": "scheduling-1",
        "developmentSeeds": list(seeds),
    }


def _instance(seed: int) -> dict:
    rng = Random(seed)
    return {
        "jobs": [
            {
                "id": index,
                "duration": rng.randint(1, 12),
                "weight": rng.choice((1, 3)),
                "due": rng.randint(1, 100),
            }
            for index in range(1, JOBS + 1)
        ]
    }


def _valid_seeds(seeds: list[int]) -> bool:
    return (
        bool(seeds)
        and all(type(s) is int and 0 <= s < 2**32 for s in seeds)
        and len(set(seeds)) == len(seeds)
    )


def evaluate(seeds: Iterable[int], *, dataset: list[dict] | None = None) -> dict:
    from .solver import solve

    seeds = list(seeds)
    if not _valid_seeds(seeds):
        raise ValueError("需要非空、不重复的无符号 32 位种子列表")
    if dataset is not None:
        dataset = validate_dataset(dataset)
        if tuple(seeds) != DEV_SEEDS[: len(dataset)]:
            raise ValueError("上传数据只能按实例顺序配对开发集种子")
    cases = []
    for index, seed in enumerate(seeds):
        data = dataset[index] if dataset is not None else _instance(seed)
        run = solve(data)
        case_id = (
            f"dev-{DEV_SEEDS.index(seed) + 1:02d}"
            if seed in DEV_SEEDS
            else f"case-{seed}"
        )
        cases.append(
            {
                "id": case_id,
                "seed": seed,
                "solverSeed": (seed + 111) % 2**32,
                "instance": data,
                **run,
                **score(data, run["order"]),
            }
        )
    return _summarize(cases)


def _summarize(cases: list[dict]) -> dict:
    valid = all(c["valid"] for c in cases)
    return {
        "valid": valid,
        "weightedCompletion": sum(c["weightedCompletion"] for c in cases)
        if valid
        else None,
        "calls": sum(c["calls"] for c in cases),
        "cases": cases,
    }


def compare(a: dict, b: dict) -> int:
    """Negative when a wins. Invalid scores cannot beat a valid order."""
    if not a["valid"] or not b["valid"]:
        return int(b["valid"]) - int(a["valid"])
    delta = a["weightedCompletion"] - b["weightedCompletion"]
    return (delta > 0) - (delta < 0)


def _pairs(
    before: dict, after: dict, seeds: Iterable[int] | None = None
) -> list[tuple[dict, dict]]:
    pairs = list(zip(before["cases"], after["cases"], strict=True))
    if seeds is not None and [a["seed"] for a, _ in pairs] != list(seeds):
        raise ValueError("invalid_pairs")
    for a, b in pairs:
        if (
            a["id"] != b["id"]
            or a["seed"] != b["seed"]
            or not a["solverSeed"] == b["solverSeed"] == (a["seed"] + 111) % 2**32
            or a["instance"] != b["instance"]
        ):
            raise ValueError("invalid_pairs")
    return pairs


def first_change(parent: dict, child: dict) -> dict | None:
    for a, b in _pairs(parent, child):
        for step, (old, new) in enumerate(zip(a["order"], b["order"], strict=True), 1):
            if old != new:
                return {
                    "id": a["id"],
                    "step": step,
                    "before": {"job": old},
                    "after": {"job": new},
                }
    return None


def _cost_delta(pair: tuple[dict, dict]) -> int:
    a, b = pair
    return b["weightedCompletion"] - a["weightedCompletion"]


def feedback_for(aid: str, rule: object, before: dict, after: dict) -> dict:
    seeds = DEV_SEEDS
    instances = [case["instance"] for case in before["cases"]]
    if any("name" in sample for sample in instances):
        seeds = seeds[: len(validate_dataset(instances))]
    pairs = _pairs(before, after, seeds)
    feedback = {"id": aid, "rule": rule}
    if not after["valid"]:
        case = next(b["id"] for _, b in pairs if not b["valid"])
        return dict(feedback, case=case, reason="infeasible")
    reason = {-1: "improved", 0: "tie", 1: "higher_cost"}[compare(after, before)]
    old, new = max(pairs, key=_cost_delta)
    return dict(
        feedback,
        case=new["id"],
        reason=reason,
        weightedCompletion=[old["weightedCompletion"], new["weightedCompletion"]],
        totals={
            "weightedCompletion": [
                before["weightedCompletion"],
                after["weightedCompletion"],
            ]
        },
    )


def assess(baseline: dict, candidate: dict, seeds: list[int], regression: dict) -> dict:
    if (
        len(seeds) != HOLDOUT
        or not _valid_seeds(seeds)
        or set(seeds).intersection(DEV_SEEDS)
    ):
        raise ValueError("invalid_holdout")
    pairs = _pairs(baseline, candidate, seeds)
    results = [compare(b, a) for a, b in pairs]
    worst = next((b["id"] for a, b in pairs if not a["valid"] or not b["valid"]), None)
    if worst or not baseline["valid"] or not candidate["valid"]:
        reason = "infeasible"
    else:
        # A claimed winning total must also be reproducible from the paired orders.
        for run in (baseline, candidate):
            if run != _summarize(run["cases"]):
                raise ValueError("invalid_total")
            for case in run["cases"]:
                jobs = _instance(case["seed"])
                if (
                    jobs != case["instance"]
                    or case["calls"] != JOBS
                    or score(jobs, case["order"])["weightedCompletion"]
                    != case["weightedCompletion"]
                ):
                    raise ValueError("invalid_score")
        old, new = max(pairs, key=_cost_delta)
        worst = new["id"]
        if compare(new, old) > 0:
            reason = "cost_regression"
        elif compare(candidate, baseline) >= 0:
            reason = "no_holdout_gain"
        elif regression["exit"] != 0:
            reason = "regression_failed"
        else:
            reason = "passed"
    return {
        "status": "eligible" if reason == "passed" else "rejected",
        "reason": reason,
        "holdout": {
            "seeds": seeds,
            "baseline": baseline,
            "candidate": candidate,
            "wins": results.count(-1),
            "ties": results.count(0),
            "losses": results.count(1),
            "worst": worst,
        },
    }
