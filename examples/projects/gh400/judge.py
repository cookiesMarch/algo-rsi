"""Check the original GH400 instance and replay the routes in integer tenths."""

from hashlib import sha256
from math import isqrt

SHA256 = "c126593ac2e392a81afb4ef70a8264a7bc7a9ef95e71db0da4354df70329d261"


def _original(data):
    text = data.get("vrp")
    if (
        data.get("instance") != "R1_4_1"
        or not isinstance(text, str)
        or sha256(text.encode()).hexdigest() != SHA256
    ):
        raise ValueError("R1_4_1 原始输入校验失败")
    return text.splitlines()


def evaluate(run, data):
    _original(data)
    return replay(data, run(data), 5_000_000_000)


def replay(data, result, budget_ns):
    lines = _original(data)
    first = lines.index("NODE_COORD_SECTION")
    fields = dict(line.replace(":", "").split() for line in lines[:first])
    count = int(fields["DIMENSION"])
    service = 10 * int(fields["SERVICE_TIME"])
    capacity = int(fields["CAPACITY"])

    def section(name):
        start = lines.index(name) + 1
        # Public node 1 is the depot. Solver indices 1..400 are the customers.
        rows = (map(int, line.split()) for line in lines[start : start + count])
        return {idx - 1: values for idx, *values in rows}

    coords = section("NODE_COORD_SECTION")
    demands = section("DEMAND_SECTION")
    windows = section("TIME_WINDOW_SECTION")

    def leg(a, b):
        x, y = coords[a]
        u, v = coords[b]
        return isqrt(100 * ((x - u) ** 2 + (y - v) ** 2))

    def invalid(reason):
        return {
            "valid": False,
            "direction": "min",
            "score": None,
            "metrics": {},
            "feedback": reason,
            "artifacts": {
                "feasibility": {"checked": True, "passed": False, "checks": [reason]}
            },
        }

    if not isinstance(result, dict):
        return invalid("求解结果格式错误")
    routes, elapsed = result.get("routes"), result.get("elapsed_ns")
    if not isinstance(routes, list) or not routes:
        return invalid("限时内未找到可行路线")
    if type(elapsed) is not int or not 0 < elapsed <= budget_ns:
        return invalid("解的观测时间无效或超过时限")
    if len(routes) > int(fields["VEHICLES"]):
        return invalid("车辆数超限")

    seen = set()
    distance = 0
    for vehicle, route in enumerate(routes, 1):
        if not isinstance(route, list) or not route:
            return invalid(f"第 {vehicle} 车路线为空或格式无效")
        previous = load = 0
        clock = windows[0][0] * 10
        for idx in route:
            if type(idx) is not int or not 0 < idx < count or idx in seen:
                return invalid(f"第 {vehicle} 车客户编号越界或重复")
            seen.add(idx)
            load += demands[idx][0]
            if load > capacity:
                return invalid(f"第 {vehicle} 车载重超过 {capacity}")
            step = leg(previous, idx)
            distance += step
            ready, due = windows[idx]
            clock = max(clock + step, ready * 10)
            if clock > due * 10:
                return invalid(f"客户 {idx} 超过服务时间窗")
            clock += service
            previous = idx
        home = leg(previous, 0)
        if clock + home > windows[0][1] * 10:
            return invalid(f"第 {vehicle} 车回仓超时")
        distance += home
    if len(seen) != count - 1:
        return invalid(f"遗漏 {count - 1 - len(seen)} 位客户")

    score = distance / 10
    return {
        "valid": True,
        "score": score,
        "direction": "min",
        "metrics": {"vehicles": len(routes), "distance": score, "customers": len(seen)},
        "feedback": f"逐车校验可行。共 {len(routes)} 车，距离 {score:.1f}。",
        "artifacts": {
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
            "routes": routes,
            "elapsed_ns": elapsed,
        },
    }
