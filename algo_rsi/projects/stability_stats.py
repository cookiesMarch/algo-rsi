"""Compare frozen GH1000 results paired by seed and by instance."""

from math import isfinite
from statistics import mean, median, pstdev


def _distance_units(row):
    distance = row.get("distance")
    if type(distance) in (int, float) and isfinite(distance) and distance >= 0:
        return round(distance * 10)
    return None


def _distance(units):
    return units / 10 if units is not None else None


def _total(distances):
    if None in distances:
        return None
    return sum(distances)


def _reason(row, units, label):
    if row.get("valid") is not True:
        return f"{label}：" + (row.get("feedback") or "求解无效")
    if units is None or type(row.get("vehicles")) is not int or row["vehicles"] < 1:
        return f"{label}：求解结果缺少有效距离或车次"
    return ""


def _pair(seed, originals, winners):
    if len(originals) != 6 or len(winners) != 6:
        raise ValueError("GH1000 配对复测要求每组各六例")
    instances, before, after = [], [], []
    for original, winner in zip(originals, winners, strict=True):
        name = original["name"]
        if name != winner["name"]:
            raise ValueError("GH1000 配对实例名称或顺序不一致")
        baseline, candidate = _distance_units(original), _distance_units(winner)
        before.append(baseline)
        after.append(candidate)
        cap, vehicles = original.get("vehicles"), winner.get("vehicles")
        reasons = [
            reason
            for reason in (
                _reason(original, baseline, "原版"),
                _reason(winner, candidate, "候选"),
            )
            if reason
        ]
        if not reasons and vehicles > cap:
            reasons.append(f"车次 {vehicles} 超过原版上限 {cap}")
        instances.append(
            {
                "name": name,
                "baseline": _distance(baseline),
                "candidate": _distance(candidate),
                "cap": cap,
                "vehicles": vehicles,
                "passed": not reasons,
                "reason": "；".join(reasons),
            }
        )
    baseline, candidate = _total(before), _total(after)
    failed = [row for row in instances if not row["passed"]]
    reason = "；".join(f"{row['name']} · {row['reason']}" for row in failed)
    if not reason and not baseline:
        reason = "原版总距离为零，无法计算改善率"
    return {
        "seed": seed,
        "baseline": _distance(baseline),
        "candidate": _distance(candidate),
        "gain": None if reason else (baseline - candidate) * 100 / baseline,
        "passed": len(instances) - len(failed),
        "total": len(instances),
        "reason": reason,
        "instances": instances,
    }


def group(pairs):
    """Report paired improvement in percent and population deviation in points."""
    rows = [_pair(seed, original, winner) for seed, original, winner in pairs]
    gains = [row["gain"] for row in rows if row["gain"] is not None]
    return {
        "mean": mean(gains) if gains else None,
        "median": median(gains) if gains else None,
        "std": pstdev(gains) if gains else None,
        "wins": sum(gain > 0 for gain in gains),
        "ties": sum(gain == 0 for gain in gains),
        "losses": sum(gain < 0 for gain in gains),
        "invalid": len(rows) - len(gains),
        "passed": sum(row["passed"] for row in rows),
        "total": sum(row["total"] for row in rows),
        "rows": rows,
    }
