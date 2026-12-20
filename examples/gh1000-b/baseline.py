"""Local verification for the original, trusted project. Never runs the test set."""

import json
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import judge
import policy
import solver

ROOT = Path(__file__).resolve().parent


def run_case(row):
    data = solver.read_instance(row)
    head, xy, windows, demands = judge.parse(row)
    judge.require(
        data.num_vehicles == int(head["VEHICLES"])
        and data.vehicle_type(0).capacity[0] == int(head["CAPACITY"]) * 10,
        "车辆或容量错误",
    )
    for i, client in enumerate(data.clients(), 1):
        loc = data.location(client.location)
        judge.require(
            (loc.x, loc.y) == tuple(v * 10 for v in xy[i])
            and (client.tw_early, client.tw_late) == tuple(v * 10 for v in windows[i])
            and client.service_duration == 10 * int(head["SERVICE_TIME"])
            and client.delivery[0] == 10 * demands[i][0],
            "客户字段或量纲错误",
        )
    ref = solver.run(data, rules=None, iterations=100)
    initial = solver.run(data, rules=policy, iterations=100)
    judge.require(
        ref["routes"]
        and ref["routes"] == initial["routes"]
        and [r[1:] for r in ref["trace"]] == [r[1:] for r in initial["trace"]],
        "初始策略与官方结果不一致",
    )
    return row["name"]


def original(row):
    result = solver.solve(dict(row, original=True))
    return {"check": judge.check(row, result), "result": result}


def main():
    rows = json.loads((ROOT / "dev.json").read_text())
    hashes = json.loads((ROOT / "sources.json").read_text())["sha256"]
    judge.require(
        len(rows) == 6
        and [r["name"] for r in rows] == list(hashes)[:6]
        and all(r["sha256"] == hashes[r["name"]] for r in rows),
        "开发实例摘要或顺序不符",
    )
    with ProcessPoolExecutor(max_workers=6) as pool:
        checked = list(pool.map(run_case, rows))
        runs = list(pool.map(original, rows))
    print(
        json.dumps(
            {"seconds": 5, "seed": 42, "equivalent100": checked, "baseline": runs}
        )
    )


if __name__ == "__main__":
    main()
