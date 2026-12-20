"""Replay the submitted customer indices using only the original instance."""


def invalid(message: str) -> dict:
    return {
        "valid": False,
        "direction": "min",
        "score": None,
        "metrics": {},
        "feedback": message,
    }


def evaluate(run, data: dict) -> dict:
    routes = run(data)
    customers = data["customers"]
    if not isinstance(routes, list) or not routes:
        return invalid("请返回非空路线列表。")
    seen = set()
    distance = waiting = 0
    for route in routes:
        if not isinstance(route, list) or not route:
            return invalid("每车至少访问一位客户。")
        x = y = clock = load = 0
        for index in route:
            if (
                type(index) is not int
                or not 0 <= index < len(customers)
                or index in seen
            ):
                return invalid("客户编号重复或越界。")
            seen.add(index)
            stop = customers[index]
            load += stop["demand"]
            if load > data["capacity"]:
                return invalid("车辆超载。")
            leg = abs(stop["x"] - x) + abs(stop["y"] - y)
            distance += leg
            arrival = clock + leg
            start = max(arrival, stop["ready"])
            if start > stop["due"]:
                return invalid("未在时间窗内开始服务。")
            waiting += start - arrival
            clock = start + data["service"]
            x, y = stop["x"], stop["y"]
        home = abs(x) + abs(y)
        if clock + home > data["return_by"]:
            return invalid("回仓超时。")
        distance += home
    if len(seen) != len(customers):
        return invalid("存在漏送客户。")
    vehicles = len(routes)
    return {
        "valid": True,
        "score": 50 * vehicles + distance,
        "direction": "min",
        "metrics": {"vehicles": vehicles, "distance": distance, "waiting": waiting},
        "feedback": f"共 {vehicles} 车，路程 {distance}，等待 {waiting}。可调整首站与后续停靠顺序。",
        "artifacts": {"routes": routes},
    }
