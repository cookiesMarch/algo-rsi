"""Frozen GH400 validator, usable as a self-contained project evaluator."""

from math import isfinite, isqrt
from time import perf_counter_ns

SECONDS = 3


def check(ok):
    if not ok:
        raise ValueError("请检查 GH400 实例格式或求解时限")


NS = 10**9


def _limit(seconds):
    check(type(seconds) in (int, float) and isfinite(seconds) and seconds > 0)
    return int(seconds * NS)


def _data(raw):
    # Only the study's frozen public GH400 format. No file names or reference
    # costs are passed to the solver. All times are integer tenths.
    lines = raw.splitlines()
    header = lines.index("NODE_COORD_SECTION")
    fields = dict(line.replace(":", "").split() for line in lines[:header])
    check(fields["DIMENSION"] == "401" and fields["TYPE"] == "CVRPTW")
    check(fields["EDGE_WEIGHT_TYPE"] == "EUC_2D")

    def section(name, width):
        start = lines.index(name) + 1
        rows = [list(map(int, line.split())) for line in lines[start : start + 401]]
        check([r[0] for r in rows] == list(range(1, 402)))
        check(all(len(row) == width + 1 for row in rows))
        return [row[1:] for row in rows]

    return {
        "coords": section("NODE_COORD_SECTION", 2),
        "demand": [d for (d,) in section("DEMAND_SECTION", 1)],
        "windows": [[10 * a, 10 * b] for a, b in section("TIME_WINDOW_SECTION", 2)],
        "service": 10 * int(fields["SERVICE_TIME"]),
        "capacity": int(fields["CAPACITY"]),
        "vehicles": int(fields["VEHICLES"]),
        "seed": 42,
    }


def verify(raw, observed, seconds):
    """Recheck only the recorded solution. Do not invoke the search on replay."""
    data = _data(raw)
    limit = _limit(seconds)

    def invalid(reason):
        return {
            "valid": False,
            "score": None,
            "metrics": {},
            "direction": "min",
            "feedback": reason,
            "artifacts": {
                "feasibility": {"checked": True, "passed": False, "checks": [reason]}
            },
        }

    if not isinstance(observed, dict):
        return invalid("求解结果格式无效")
    routes = observed.get("routes")
    stamp, wall = observed.get("elapsed_ns"), observed.get("runtime_ns")
    if not isinstance(routes, list) or not routes:
        return invalid("限时内未找到可行路线")
    if (
        type(stamp) is not int
        or type(wall) is not int
        or not 0 < stamp <= min(limit, wall)
    ):
        return invalid("解的观测时间无效或超过时限")
    if len(routes) > data["vehicles"]:
        return invalid("车辆数超限")

    def leg(i, j):
        x, y = data["coords"][i]
        u, v = data["coords"][j]
        return isqrt(100 * ((x - u) ** 2 + (y - v) ** 2))

    distance = 0
    seen = set()
    for vehicle, route in enumerate(routes, 1):
        if not isinstance(route, list) or not route:
            return invalid(f"第 {vehicle} 车路线为空或格式无效")
        previous = load = 0
        clock = data["windows"][0][0]
        for idx in route:
            if type(idx) is not int or not 1 <= idx <= 400 or idx in seen:
                return invalid(f"第 {vehicle} 车客户编号越界或重复")
            seen.add(idx)
            load += data["demand"][idx]
            if load > data["capacity"]:
                return invalid(f"第 {vehicle} 车超载")
            step = leg(previous, idx)
            distance += step
            ready, due = data["windows"][idx]
            clock = max(clock + step, ready)
            if clock > due:
                return invalid(f"客户 {idx} 超过服务时间窗")
            clock += data["service"]
            previous = idx
        home = leg(previous, 0)
        if clock + home > data["windows"][0][1]:
            return invalid(f"第 {vehicle} 车回仓超时")
        distance += home
    if len(seen) != 400:
        return invalid(f"遗漏 {400 - len(seen)} 位客户")
    score = distance / 10
    return {
        "valid": True,
        "score": score,
        "direction": "min",
        "metrics": {"vehicles": len(routes), "distance": score, "customers": len(seen)},
        "feedback": f"逐车校验可行。共 {len(routes)} 车，距离 {score:.1f}。",
        "artifacts": {
            "routes": routes,
            "elapsed_ns": stamp,
            "runtime_ns": wall,
            "feasibility": {
                "checked": True,
                "passed": True,
                "checks": [
                    "求解时限",
                    "车辆数",
                    "客户覆盖与唯一性",
                    "载重",
                    "服务时间窗",
                    "回仓时间",
                ],
            },
        },
    }


def evaluate(run, data):
    """Score the sum, retaining every route and checking each case separately."""
    check(isinstance(data, list) and data)
    distance = vehicles = 0
    cases = []
    for case in data:
        raw = case["raw"]
        payload = _data(raw)
        payload["seconds"] = SECONDS
        start = perf_counter_ns()
        routes = run(payload)
        stamp = perf_counter_ns() - start
        observed = {"routes": routes, "elapsed_ns": stamp, "runtime_ns": stamp}
        result = verify(raw, observed, SECONDS)
        if not result["valid"]:
            result["feedback"] = f"{case['name']} · {result['feedback']}"
            return result
        distance += round(result["score"] * 10)
        vehicles += result["metrics"]["vehicles"]
        cases.append({"name": case["name"], **result["metrics"], **observed})

    score = distance / 10
    return {
        "valid": True,
        "score": score,
        "direction": "min",
        "metrics": {"vehicles": vehicles, "distance": score},
        "feedback": f"{len(cases)} 个实例逐车校验可行，合计 {vehicles} 车，距离 {score:.1f}。",
        "artifacts": {
            "cases": cases,
            "feasibility": result["artifacts"]["feasibility"],
        },
    }
