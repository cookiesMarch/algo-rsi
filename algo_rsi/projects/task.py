"""Task-level evaluation. Development and test passes never share a process."""

import csv
import re
from contextlib import nullcontext
from decimal import Decimal, InvalidOperation
from pathlib import Path

from algo_rsi.experiment.records import digest

from . import child, environment, runner, scope, timed


def disjoint(files, dev, test):
    def keys(name):
        try:
            data = child._data(Path(name).suffix.lower(), files[name])
        except (ValueError, csv.Error, RecursionError, OverflowError):
            raise ValueError("请检查开发集与独立测试集的 JSON 或 CSV 格式") from None

        def canonical(x):
            if isinstance(x, dict):
                return {k: canonical(v) for k, v in x.items()}
            if isinstance(x, list):
                return [canonical(v) for v in x]
            if isinstance(x, str) and not re.fullmatch(
                r"-?(?:0|[1-9]\d*)(?:\.\d+)?(?:[Ee][-+]?\d+)?", x
            ):
                return x
            if type(x) not in (str, int, float):
                return x
            try:
                value = Decimal(str(x))
            except InvalidOperation:
                return x
            if not value:
                return "0"
            # Strip only insignificant zeros, without rounding large SKU identifiers.
            sign, digits, exponent = value.as_tuple()
            coefficient = "".join(map(str, digits)).rstrip("0")
            power = exponent + len(digits) - len(coefficient)
            return f"{'-' if sign else ''}{coefficient}e{power}"

        rows = data if isinstance(data, list) else [data]
        return {digest(canonical(x)) for x in rows}

    a, b = keys(dev), keys(test)
    scope.check(a and b and not (a & b), "开发集与独立集不能为空或含相同实例")


def score(files, config, candidate=None, *, test=False, site=None, solve_times=None):
    if not test and timed.matches(files, config):
        scope.check("solverSeconds" not in config, "此任务固定使用 5 秒求解时限")
        scope.check("environment" not in config, "此固定任务使用预设依赖环境")
        return timed.score(files, candidate or files)
    environment.authorize(files, config)
    data = config["test" if test else "development"]

    def sources(tree):
        return {k: v for k, v in tree.items() if k.endswith(".py") or k == data}

    activation = (
        environment.activate(files, config["environment"])
        if "environment" in config and site is None
        else nullcontext(site)
    )
    with activation as dependency_site:
        result = runner.evaluate(
            sources(candidate or files),
            config["entry"],
            config["evaluator"],
            data,
            config["direction"],
            pristine=sources(files),
            solver_seconds=config["environment"]["solverSeconds"]
            if environment.long_task(config)
            else scope.solve_limit(config),
            dependency_site=dependency_site,
            solve_times=solve_times,
        )
    # Old plans required an auxiliary metric to be present in both stages.
    # Preserve that evaluation contract for existing records.
    if result["valid"] and (test or "searchGuards" not in config):
        scope.check(
            config["guards"].keys() <= result["metrics"].keys(),
            "评测结果缺少指定的保护指标",
        )
    return result


def review_output(files, config, measured, key):
    """Re-score a saved output using the pinned judge without executing the solver."""
    data = config["development"]
    value = measured.get("artifacts", {}).get(key)
    scope.check(isinstance(value, list) and value)
    # Only the registered single-call numeric profile has an invertible artifact.
    return runner.evaluate(
        {k: v for k, v in files.items() if k.endswith(".py") or k == data},
        config["entry"],
        config["evaluator"],
        data,
        config["direction"],
        fixture_outputs=(value,),
    )


def require_search_baseline(config, metrics):
    missing = config.get("searchGuards", {}).keys() - metrics.keys()
    scope.check(not missing, "开发基线缺少搜索保护指标 · " + "、".join(sorted(missing)))


def enforce_search_guards(result, config, baseline_metrics):
    guards = config.get("searchGuards", {})
    if not guards or not result["valid"]:
        return result
    require_search_baseline(config, baseline_metrics)
    failures = []
    for name, direction in sorted(guards.items()):
        before = baseline_metrics[name]
        after = result["metrics"].get(name)
        if after is None or (after > before if direction == "min" else after < before):
            failures.append(
                {
                    "name": name,
                    "direction": direction,
                    "baseline": before,
                    "value": after,
                }
            )
    if not failures:
        return result
    reasons = [
        f"{item['name']} 缺失"
        if item["value"] is None
        else f"{item['name']} {item['baseline']} → {item['value']}"
        for item in failures
    ]
    return result | {
        "valid": False,
        "score": None,
        "feedback": ("搜索保护指标未通过 · " + "、".join(reasons))[:512],
        "searchGuard": {"observedScore": result["score"], "failures": failures},
    }


def measure(files, config, candidate, *, test=False, site=None, solve_times=None):
    try:
        return score(
            files, config, candidate, test=test, site=site, solve_times=solve_times
        )
    except (ValueError, RuntimeError, OSError):
        return {
            "valid": False,
            "score": None,
            "direction": config["direction"],
            "metrics": {},
            "feedback": "运行失败或结果无效",
            "artifacts": {},
        }


def assess(files, config, winner, *, site=None):
    base = measure(files, config, files, test=True, site=site)
    child = measure(files, config, winner, test=True, site=site)

    def gain(a, b, direction):
        return (a - b) if direction == "min" else (b - a)

    if not (base["valid"] and child["valid"]):
        reason = "评测无效"
    elif gain(base["score"], child["score"], config["direction"]) <= 0:
        reason = "独立集主分未严格改善"
    else:
        failed = [
            k
            for k, d in config["guards"].items()
            if gain(base["metrics"][k], child["metrics"][k], d) < 0
        ]
        reason = "保护指标退化 · " + "、".join(failed) if failed else ""
    return {
        "passed": not reason,
        "reason": reason or "主分改善且保护指标未退化",
        "baseline": base,
        "candidate": child,
    }
