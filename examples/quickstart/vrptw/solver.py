"""Trusted-local ALNS V2 entry point. The platform uses its isolated executor."""

from math import isqrt
from time import perf_counter

import algorithm
import judge


def solve(payload):
    seed = 42
    vehicle_cap = payload.get("vehicle_cap")
    head, coords, windows, demands = judge.parse(payload)
    parsed = [
        {key: head[key] for key in ("SERVICE_TIME", "CAPACITY", "VEHICLES")},
        coords,
        windows,
        demands,
    ]
    snapshots = []
    started = perf_counter()

    def elapsed():
        return perf_counter() - started

    def publish(routes):
        stamp = int(elapsed() * 1_000_000_000)
        if stamp <= 5_000_000_000:
            snapshots.append((stamp, [list(route) for route in routes]))

    profile = algorithm.search(parsed, publish, elapsed, seed, vehicle_cap)

    def distance(a, b):
        x, y = coords[a]
        u, v = coords[b]
        return isqrt(100 * ((x - u) ** 2 + (y - v) ** 2))

    observed = compliant = None
    for stamp, routes in snapshots:
        cost = sum(
            distance(a, b) for route in routes for a, b in zip([0, *route], [*route, 0])
        )
        report = {
            "routes": routes,
            "trace": [[stamp, cost, len(routes)]],
            "fixed_iterations": None,
            "seed": seed,
        }
        try:
            judge.check(payload, report)
        except ValueError:
            continue
        if observed is None or cost < observed["trace"][0][1]:
            observed = report
        within_cap = vehicle_cap is None or len(routes) <= vehicle_cap
        if within_cap and (compliant is None or cost < compliant["trace"][0][1]):
            compliant = report
    report = (
        compliant
        or observed
        or {
            "routes": [],
            "trace": [],
            "fixed_iterations": None,
            "seed": seed,
        }
    )
    return {**report, "profile": profile}


if __name__ == "__main__":
    import json
    from pathlib import Path

    for case in json.loads(Path(__file__).with_name("dev.json").read_text()):
        result = solve(case)
        print(
            json.dumps({**judge.check(case, result), "profile": result["profile"]}),
            flush=True,
        )
