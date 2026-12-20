"""Synthetic delivery instances using the archived solver's random stream."""

from collections.abc import Iterator
from math import atan2, ceil, floor, sqrt

CUSTOMERS = 24
CAPACITY = 30
MASK = (1 << 32) - 1


def random_stream(seed: int) -> Iterator[float]:
    # Match JavaScript's unsigned shifts and low 32 bits of Math.imul.
    state = seed
    while True:
        state = (state + 0x6D2B79F5) & MASK
        x = ((state ^ (state >> 15)) * (state | 1)) & MASK
        x ^= (x + (x ^ (x >> 7)) * (x | 61)) & MASK
        yield (x ^ (x >> 14)) / (1 << 32)


def distance(a: dict, b: dict) -> float:
    return sqrt((a["x"] - b["x"]) ** 2 + (a["y"] - b["y"]) ** 2)


def instance(seed: int) -> dict:
    rng = random_stream(seed)
    depot = {
        "id": 0,
        "x": 50,
        "y": 50,
        "demand": 0,
        "ready": 0,
        "due": 180,
        "service": 0,
    }
    customers = [depot]
    centers = [(15 + next(rng) * 70, 15 + next(rng) * 70) for _ in range(4)]
    for i in range(1, CUSTOMERS + 1):
        center = centers[int(next(rng) * len(centers))]
        x, y = (floor(value + next(rng) * 30 - 15 + 0.5) for value in center)
        customers.append(
            {"id": i, "x": x, "y": y, "demand": 2 + int(next(rng) * 6), "service": 4}
        )

    # Only the windows survive the feasible sweep. No route is sent to the solver.
    previous = depot
    load = time = 0
    for c in sorted(customers[1:], key=lambda p: atan2(p["y"] - 50, p["x"] - 50)):
        if load + c["demand"] > CAPACITY:
            previous = depot
            load = time = 0
        load += c["demand"]
        time += distance(previous, c) + next(rng) * 8
        c["ready"] = max(0, floor(time - 8 - next(rng) * 35))
        c["due"] = ceil(time + 10 + next(rng) * 40)
        time += c["service"]
        depot["due"] = max(depot["due"], ceil(time + distance(c, depot)) + 15)
        previous = c
    return {"seed": seed, "capacity": CAPACITY, "customers": customers}
