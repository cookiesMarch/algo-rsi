"""Independent integer route replay. No solver imports. Host freezes the clock and inputs."""

from hashlib import sha256
from math import isqrt
from statistics import mean


def require(ok, reason):
    if not ok:
        raise ValueError(reason)


def parse(row):
    text = row["raw"]
    require(sha256(text.encode()).hexdigest() == row["sha256"], "实例摘要不符")
    lines = text.splitlines()
    head = dict(
        r.replace(":", "").split() for r in lines[: lines.index("NODE_COORD_SECTION")]
    )
    require(
        head["NAME"] == row["name"]
        and head["DIMENSION"] == "1001"
        and head["EDGE_WEIGHT_TYPE"] == "EUC_2D"
        and head["TYPE"] == "VRPTW",
        "实例头不符",
    )
    require(lines[lines.index("DEPOT_SECTION") + 1].strip() == "1", "仓库编号不符")

    def section(tag, width):
        pos = lines.index(tag + "_SECTION") + 1
        rows = [list(map(int, line.split())) for line in lines[pos : pos + 1001]]
        require(
            len(rows) == 1001
            and all(len(v) == width + 1 and v[0] == i + 1 for i, v in enumerate(rows)),
            tag + " 行数或编号不符",
        )
        return [v[1:] for v in rows]

    return (
        head,
        section("NODE_COORD", 2),
        section("TIME_WINDOW", 2),
        section("DEMAND", 1),
    )


def check(row, result):
    head, xy, windows, demands = parse(row)
    limit = int(head["CAPACITY"])
    service = 10 * int(head["SERVICE_TIME"])
    tours = result["routes"]
    trace = result["trace"]
    require(result["fixed_iterations"] is None and trace and tours, "没有限时可行解")
    require(0 < len(tours) <= int(head["VEHICLES"]), "超过实例车次上限")
    previous, best = 0, float("inf")
    for ns, distance, count in trace:
        require(
            type(ns) is int
            and previous <= ns <= 5_000_000_000
            and 0 < distance < best
            and count > 0,
            "记录超时或轨迹无效",
        )
        previous, best = ns, distance

    def leg(i, j):
        x, y = xy[i]
        u, v = xy[j]
        return isqrt(100 * ((x - u) ** 2 + (y - v) ** 2))

    seen = set()
    total = 0
    for tour in tours:
        require(tour, "空路线")
        load = prev = 0
        time = 10 * windows[0][0]
        for i in tour:
            require(
                type(i) is int and 1 <= i <= 1000 and i not in seen, "客户重复或越界"
            )
            seen.add(i)
            load += demands[i][0]
            require(load <= limit, "容量超限")
            step = leg(prev, i)
            total += step
            time = max(time + step, 10 * windows[i][0])
            require(time <= 10 * windows[i][1], "服务开始超时")
            time += service
            prev = i
        total += leg(prev, 0)
        require(time + leg(prev, 0) <= 10 * windows[0][1], "回仓超时")
    require(len(seen) == 1000, "遗漏客户")
    require(best == total and trace[-1][2] == len(tours), "距离或车次复算不符")
    return {
        "name": row["name"],
        "distance": total / 10,
        "vehicles": len(tours),
        "found_ns": previous,
        "seed": result["seed"],
    }


def compare(base, rows):
    require(len(base) == len(rows) == 6, "缺少实例")
    gains, breaches = [], []
    for a, b in zip(base, rows, strict=True):
        require((a["name"], a["seed"]) == (b["name"], b["seed"]), "实例或种子不匹配")
        if b["vehicles"] > a["vehicles"]:
            breaches.append(b["name"])
        gains.append(100 * (a["distance"] - b["distance"]) / a["distance"])
    # check() exposes verified integer tenths as decimal distances.
    baseline_tenths = sum(round(row["distance"] * 10) for row in base)
    candidate_tenths = sum(round(row["distance"] * 10) for row in rows)
    return {
        "baselineDistance": baseline_tenths / 10,
        "distance": candidate_tenths / 10,
        "meanGainPct": mean(gains),
        "vehicleBreaches": breaches,
        "retain": not breaches and candidate_tenths < baseline_tenths,
    }


def evaluate(run, data):
    """The host may cache the same seed's pristine run across candidates."""
    try:
        require(
            len(data) == 6 and len({x["name"] for x in data}) == 6, "须提供六个不同实例"
        )
        base = [check(row, run(dict(row, original=True))) for row in data]
        rows = [check(row, run(row)) for row in data]
        outcome = compare(base, rows)
    except (ValueError, TypeError, KeyError, IndexError) as exc:
        return {
            "valid": False,
            "score": None,
            "direction": "min",
            "feedback": str(exc),
            "metrics": {},
        }
    metrics = {f"vehicles{i + 1}": r["vehicles"] for i, r in enumerate(rows)}
    metrics["distance"] = outcome["distance"]
    metrics["meanGainPct"] = outcome["meanGainPct"]
    failures = outcome["vehicleBreaches"]
    return {
        "valid": not failures,
        "score": None if failures else outcome["distance"],
        "direction": "min",
        "metrics": metrics,
        "feedback": "车次增加 " + ", ".join(failures)
        if failures
        else "六例路线复算通过",
        "artifacts": {
            "instances": rows,
            "baseline": base,
            "comparison": outcome,
            "feasibility": {"checked": True, "passed": not failures},
        },
    }
