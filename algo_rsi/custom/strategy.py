"""Search parameters are independent of the per-run model authorization."""

import math

from algo_rsi.limits import MAX_SEARCH_CALLS


def _preset(iterations, islands, population, archive, patience):
    return {
        "iterations": iterations,
        "patience": patience,
        "target": None,
        "seconds": 0,
        "islands": islands,
        "population": population,
        "archive": archive,
        "bins": 10,
        "exploration": 25,
        "exploitation": 65,
        "weighted": 10,
        "migrationInterval": 5,
        "migrationRate": 10,
        "seed": 42,
    }


PRESETS = {
    "quick": _preset(10, 1, 10, 3, 0),
    "standard": _preset(50, 3, 50, 10, 12),
    "deep": _preset(200, 5, 200, 30, 40),
    "research": _preset(1000, 8, 1000, 100, 150),
}

# An explicit zero disables only the patience or time condition, or migration.
BOUNDS = {
    "iterations": (1, MAX_SEARCH_CALLS, "有效迭代次数"),
    "patience": (0, MAX_SEARCH_CALLS, "无改善轮数"),
    "seconds": (0, 86400, "时间上限"),
    "islands": (1, 16, "岛屿数"),
    "population": (2, 2000, "种群容量"),
    "archive": (1, 1000, "精英档案容量"),
    "bins": (1, 100, "特征分箱数"),
    "exploration": (0, 100, "探索比例"),
    "exploitation": (0, 100, "精英利用比例"),
    "weighted": (0, 100, "加权采样比例"),
    "migrationInterval": (1, 1000, "迁移间隔"),
    "migrationRate": (0, 100, "迁移比例"),
    "seed": (0, 2**31 - 1, "随机种子"),
}


def validate(strategy, *, allow_followup=False):
    required = PRESETS["quick"].keys()
    optional = {"followNewBest", "qualitySearch", "searchMode"} if allow_followup else set()
    if (
        not isinstance(strategy, dict)
        or not required <= strategy.keys() <= required | optional
    ):
        raise ValueError("请检查进化策略的参数")
    if "followNewBest" in strategy and type(strategy["followNewBest"]) is not bool:
        raise ValueError("进化策略的最佳版本跟进须为布尔值")
    if "qualitySearch" in strategy and type(strategy["qualitySearch"]) is not bool:
        raise ValueError("进化策略的搜索质量优化须为布尔值")
    if "searchMode" in strategy:
        if strategy["searchMode"] not in ("native", "adaptive"):
            raise ValueError("搜索方式须为 native 或 adaptive")
        if strategy.get("qualitySearch") is not True or strategy.get("followNewBest"):
            raise ValueError("原生或自适应搜索须启用质量搜索，且不能单独开启最佳版本跟进")
    for key, (low, high, name) in BOUNDS.items():
        value = strategy[key]
        if type(value) is not int or not low <= value <= high:
            raise ValueError(f"{name}须为 {low}–{high} 的整数")
    target = strategy["target"]
    if target is not None and (
        type(target) not in (int, float)
        or abs(target) > 2**53 - 1
        or not math.isfinite(target)
    ):
        raise ValueError("目标分须为有限数值且绝对值不超过 9007199254740991")
    if strategy["population"] < max(strategy["islands"], strategy["archive"]):
        raise ValueError("种群容量不能小于岛屿数或精英档案容量")
    if sum(strategy[k] for k in ("exploration", "exploitation", "weighted")) != 100:
        raise ValueError("三种采样比例之和须为 100%")
    return strategy


def recommend_budget(strategy, *, limit):
    """Suggest population parameters without changing any stopping limit.

    Use the call/iteration ceiling as an optimistic planning bound. Runtime,
    failures, target and patience can all reduce actual valid iterations.
    """
    validate(strategy, allow_followup=True)
    if type(limit) is not int or limit < 1:
        raise ValueError("调用上限须为正整数")
    rounds = min(limit, strategy["iterations"])
    islands = min(strategy["islands"], max(1, rounds // 4))
    population = min(strategy["population"], rounds + 1)
    archive = min(strategy["archive"], (rounds + 3) // 4, population)
    interval = strategy["migrationInterval"]
    rate = strategy["migrationRate"] if islands > 1 else 0
    if rate:
        interval = min(interval, rounds // (2 * islands))
    return {
        "islands": islands,
        "population": population,
        "archive": archive,
        "migrationInterval": interval,
        "migrationRate": rate,
    }


def stop_reason(strategy, *, limit, attempts, valid, stale, best, direction, elapsed):
    """Return the first satisfied condition. Failures use attempts, never patience."""
    target = strategy["target"]
    if target is not None and (
        best <= target if direction == "min" else best >= target
    ):
        return "target"
    if strategy["seconds"] and elapsed >= strategy["seconds"]:
        return "time"
    if valid >= strategy["iterations"]:
        return "iterations"
    if strategy["patience"] and stale >= strategy["patience"]:
        return "patience"
    if attempts >= limit:
        return "calls"
    return None
