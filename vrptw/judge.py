"""Independent evaluation. Only an instance and a sequence of routes cross this boundary."""

from math import hypot, isfinite


def _valid_instance(data: dict) -> bool:
    def number(value: object) -> bool:
        try:
            return type(value) in (float, int) and isfinite(value)
        except OverflowError:
            return False

    if (
        not isinstance(data, dict)
        or not number(data.get("capacity"))
        or data["capacity"] <= 0
    ):
        return False
    nodes = data.get("customers")
    if not isinstance(nodes, list) or not nodes:
        return False
    for i, c in enumerate(nodes):
        if not isinstance(c, dict) or type(c.get("id")) is not int or c["id"] != i:
            return False
        if not number(c.get("x")) or not number(c.get("y")):
            return False
        if any(
            not number(c.get(k)) or c[k] < 0
            for k in ("ready", "due", "service", "demand")
        ):
            return False
        if c["ready"] > c["due"]:
            return False
    return True


def score(data: dict, routes: list, *, check_depot: bool = True) -> dict:
    if not _valid_instance(data):
        return {
            "valid": False,
            "errors": ["实例的容量、节点或时间窗无效"],
            "vehicles": None,
            "distance": None,
        }
    nodes = data["customers"]
    depot = nodes[0]
    visited = set()
    errors = []
    total = 0.0
    if not isinstance(routes, list):
        return {
            "valid": False,
            "errors": ["路线格式错误"],
            "vehicles": None,
            "distance": None,
        }
    for index, route in enumerate(routes, 1):
        if not isinstance(route, list) or not route:
            errors.append(f"路线 {index} 须为非空客户编号数组")
            continue
        previous = depot
        time = load = 0
        for i in route:
            if type(i) is not int or not 0 < i < len(nodes):
                errors.append(f"路线 {index} 含未知客户编号")
                continue
            if i in visited:
                errors.append(f"客户 {i} 重复服务")
            visited.add(i)
            c = nodes[i]
            leg = _travel(previous, c)
            total += leg
            start = max(c["ready"], time + leg)
            if start > c["due"]:
                errors.append(f"客户 {i} 开始服务超时")
            time = start + c["service"]
            load += c["demand"]
            previous = c
        if load > data["capacity"]:
            errors.append(f"路线 {index} 超过车辆容量")
        leg = _travel(previous, depot)
        total += leg
        if check_depot and time + leg > depot["due"]:
            errors.append(f"路线 {index} 回仓超时")
    if len(visited) != len(nodes) - 1:
        errors.append(f"漏送 {len(nodes) - 1 - len(visited)} 个客户")
    if not isfinite(total):
        errors.append("总距离必须为有限数")
    return {
        "valid": not errors,
        "errors": errors,
        "vehicles": None if errors else len(routes),
        "distance": None if errors else total,
    }


def _travel(a: dict, b: dict) -> float:
    dx, dy = a["x"] - b["x"], a["y"] - b["y"]
    return hypot(dx, dy)


def probe(*, check_depot: bool = True) -> list[dict]:
    # Arrival at 5, wait until 6, finish at 8, reach #2 at 13, return at 23.
    depot = {"id": 0, "x": 0, "y": 0, "demand": 0, "ready": 0, "due": 40, "service": 0}
    first = {"id": 1, "x": 3, "y": 4, "demand": 1, "ready": 6, "due": 8, "service": 2}
    second = {"id": 2, "x": 6, "y": 8, "demand": 1, "ready": 0, "due": 30, "service": 0}
    data = {"capacity": 2, "customers": [depot, first, second]}

    def deadline(i: int, due: int) -> dict:
        nodes = data["customers"].copy()
        nodes[i] = dict(nodes[i], due=due)
        return dict(data, customers=nodes)

    probes = []
    for name, sample, routes, rejection in [
        ("已知代价", data, [[1, 2]], None),
        ("准点开始服务", deadline(1, 6), [[1, 2]], None),
        ("准点回仓", deadline(0, 23), [[1, 2]], None),
        ("漏送客户", data, [[1]], "漏送"),
        ("重复服务", data, [[1, 2], [2]], "重复"),
        ("车辆超载", dict(data, capacity=1), [[1, 2]], "容量"),
        ("客户服务超时", data, [[2, 1]], "服务超时"),
        ("回仓超时", deadline(0, 22), [[1, 2]], "回仓超时"),
        ("未知客户编号", data, [[1, 2, 99]], "未知"),
        ("空车路线", data, [[1, 2], []], "非空"),
    ]:
        result = score(sample, routes, check_depot=check_depot)
        if rejection:
            passed = not result["valid"] and any(
                rejection in e for e in result["errors"]
            )
        else:
            passed = (
                result["valid"] and result["vehicles"] == 1 and result["distance"] == 20
            )
        expected = "拒绝" if rejection else "1 辆车，距离 20"
        actual = (
            "、".join(result["errors"])
            or f"{result['vehicles']} 辆车，距离 {result['distance']:g}"
        )
        probes.append(
            {
                "name": name,
                "passed": passed,
                "detail": f"预期{expected}，实际{actual}",
                "instance": sample,
                "routes": routes,
                "result": result,
            }
        )
    return probes
