"""Related removal and regret repair, with a fixed simulated annealing budget."""

from collections.abc import Iterator
from dataclasses import dataclass
from math import exp, inf, isfinite

from .instances import distance, random_stream
from .priority import priority

ROUNDS = 20
REMOVE = 7
type Routes = list[list[int]]


@dataclass
class Option:
    customer: int
    vehicle: int
    index: int
    cost: float
    second: float = inf

    def rank(self, demand: int, due: int) -> float:
        if self.second == inf:
            return inf
        value = priority(self.cost, self.second, demand, due)
        if not isfinite(value):
            raise ValueError("回插优先级必须为有限数")
        return value


class Search:
    def __init__(self, data: dict):
        self.nodes = data["customers"]
        self.capacity = data["capacity"]
        self.d = [[distance(a, b) for a in self.nodes] for b in self.nodes]
        self.calls = 0
        self.trace = []

    def feasible(self, route: list[int]) -> bool:
        time = previous = 0
        for i in route:
            c = self.nodes[i]
            time = max(c["ready"], time + self.d[previous][i])
            if time > c["due"]:
                return False
            time += c["service"]
            previous = i
        return time + self.d[previous][0] <= self.nodes[0]["due"]

    def option(self, routes: Routes, loads: list[int], i: int) -> Option:
        demand = self.nodes[i]["demand"]
        if demand > self.capacity or not self.feasible([i]):
            raise ValueError("客户无法单独配送")
        # Regret compares distinct vehicles, including opening one at a fixed penalty.
        choice = Option(i, len(routes), 0, 300 + 2 * self.d[0][i])
        for vehicle, path in enumerate(routes):
            if loads[vehicle] + demand > self.capacity:
                continue
            best = inf
            for j in range(len(path) + 1):
                a = path[j - 1] if j else 0
                b = path[j] if j < len(path) else 0
                delta = self.d[a][i] + self.d[i][b] - self.d[a][b]
                if delta < best and self.feasible(path[:j] + [i] + path[j:]):
                    best, position = delta, j
            if best < choice.cost:
                choice = Option(i, vehicle, position, best, choice.cost)
            else:
                choice.second = min(choice.second, best)
        return choice

    def choose(self, options: list[Option], iteration: int, step: int) -> Option:
        ranks = []
        for option in options:
            c = self.nodes[option.customer]
            ranks.append(option.rank(c["demand"], c["due"]))
            self.calls += int(isfinite(option.second))
        # max returns the first maximum, preserving pending order even for forced moves.
        pos = max(range(len(options)), key=ranks.__getitem__)
        chosen = options[pos]
        c = self.nodes[chosen.customer]
        forced = chosen.second == inf
        self.trace.append(
            {
                "round": iteration,
                "step": step,
                "customer": chosen.customer,
                "vehicle": chosen.vehicle,
                "index": chosen.index,
                "cost": chosen.cost,
                "second": None if forced else chosen.second,
                "demand": c["demand"],
                "due": c["due"],
                "priority": None if forced else ranks[pos],
            }
        )
        return chosen

    def refill(
        self, routes: Routes, pending: list[int], iteration: int
    ) -> tuple[Routes, float]:
        loads = [sum(self.nodes[i]["demand"] for i in path) for path in routes]
        step = 0
        while pending:
            step += 1
            if iteration == 0:
                i = min(pending, key=lambda i: self.nodes[i]["due"])
                chosen = self.option(routes, loads, i)
            else:
                options = [self.option(routes, loads, i) for i in pending]
                chosen = self.choose(options, iteration, step)
            if chosen.vehicle == len(routes):
                routes.append([])
                loads.append(0)
            routes[chosen.vehicle].insert(chosen.index, chosen.customer)
            loads[chosen.vehicle] += self.nodes[chosen.customer]["demand"]
            pending.remove(chosen.customer)
        # Keep JS left-to-right additions. Python 3.12 sum uses compensated floats.
        length = 0.0
        for path in routes:
            for a, b in zip([0, *path], [*path, 0]):
                length += self.d[a][b]
        return routes, length

    def remove_related(
        self, routes: Routes, rng: Iterator[float]
    ) -> tuple[Routes, list[int]]:
        ids = [i for path in routes for i in path]
        anchor = ids[int(next(rng) * len(ids))]
        ready = self.nodes[anchor]["ready"]
        pending = sorted(
            ids,
            key=lambda i: (
                self.d[anchor][i] + 0.35 * abs(self.nodes[i]["ready"] - ready)
            ),
        )[:REMOVE]
        remaining = [[i for i in path if i not in pending] for path in routes]
        return [path for path in remaining if path], pending


def solve(data: dict, seed: int) -> dict:
    rng = random_stream(seed)
    search = Search(data)
    current, length = search.refill([], list(range(1, len(search.nodes))), 0)
    best, shortest = current, length
    for step in range(ROUNDS):
        routes, pending = search.remove_related(current, rng)
        candidate, total = search.refill(routes, pending, step + 1)
        delta = total - length
        temperature = 12 * 0.05 ** (step / ROUNDS)
        if len(candidate) < len(current) or (
            len(candidate) == len(current)
            and (delta <= 0 or next(rng) < exp(-delta / temperature))
        ):
            current, length = candidate, total
            if (len(current), length) < (len(best), shortest):
                best, shortest = current, length
    return {"routes": best, "calls": search.calls, "trace": search.trace}
