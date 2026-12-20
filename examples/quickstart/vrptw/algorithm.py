"""ALNS search orchestration with bounded diagnostics and route publication."""

import itertools
from math import isfinite, isqrt, log
from random import Random

import operators
import policy

CUTOFF = 4.95
DESTROY_NAMES = ("random", "worst", "related", "segment")
REPAIR_NAMES = ("cheapest", "regret")


class Deadline(Exception):
    pass


class Run:
    def __init__(self, publish, elapsed, seed, vehicle_cap):
        self.rules = policy
        self.publish = publish
        self.elapsed = elapsed
        self.rng = Random(seed)
        self.vehicle_cap = vehicle_cap
        self.profile = {
            "iterations": 0,
            "stale_iterations": 0,
            "max_stale_iterations": 0,
        }
        self.best_by_vehicles = {}
        self.best_observed = float("inf")
        self.best_compliant = float("inf")

    def initialize(self, parsed):
        head, coords, windows, demands = parsed
        self.service = int(head["SERVICE_TIME"]) * 10
        self.cap = int(head["CAPACITY"])
        self.fleet = int(head["VEHICLES"])
        self.qty = [v[0] for v in demands]
        self.lo = [10 * a for a, b in windows]
        self.hi = [10 * b for a, b in windows]
        self.ids = list(range(1, len(coords)))
        k, self.lower, self.upper, self.passes = self.rules.parameters(
            len(self.ids), (sum(self.hi[1:]) - sum(self.lo[1:])) / len(self.ids)
        )
        if not (
            1 <= k <= 150
            and 1 <= self.lower <= self.upper <= 200
            and 0 <= self.passes <= 5
        ):
            raise ValueError("ALNS parameter bounds")
        self.d = []
        self.near = [[]]
        for i, (x, y) in enumerate(coords):
            self.clock()
            dist = [isqrt(100 * ((x - u) ** 2 + (y - v) ** 2)) for u, v in coords]
            self.d.append(dist)
            if i:
                self.near.append(
                    [
                        j
                        for j in sorted(self.ids, key=lambda j: dist[j])[: k + 1]
                        if j != i
                    ][:k]
                )
        self.scale = max(1, max(map(max, self.d)))

    def clock(self):
        if self.elapsed() >= CUTOFF:
            raise Deadline

    def route(self, nodes):
        """Return immutable-by-convention route with earliest/latest start envelopes."""
        if not nodes:
            return [], 0, 0, [], []
        qty = sum(self.qty[i] for i in nodes)
        if qty > self.cap:
            return None
        seq = [0, *nodes, 0]
        early = [self.lo[0]]
        length = 0
        for a, b in itertools.pairwise(seq):
            step = self.d[a][b]
            length += step
            t = max(early[-1] + step + (self.service if a else 0), self.lo[b])
            if t > self.hi[b]:
                return None
            early.append(t)
        late = [self.hi[0]] * len(seq)
        for j in range(len(seq) - 2, 0, -1):
            a, b = seq[j], seq[j + 1]
            late[j] = min(self.hi[a], late[j + 1] - self.d[a][b] - self.service)
        return nodes, qty, length, early, late

    def slots(self, i, routes, owner, initial):
        nearby = {owner[j] for j in self.near[i] if j in owner}
        for group in (
            sorted(nearby),
            (k for k in range(len(routes)) if k not in nearby),
        ):
            best = []
            for k in group:
                nodes, load, _, early, late = routes[k]
                if load + self.qty[i] > self.cap:
                    continue
                a = 0
                for pos, b in enumerate([*nodes, 0]):
                    start = max(
                        self.lo[i],
                        early[pos] + (self.service if a else 0) + self.d[a][i],
                    )
                    finish = start + self.service + self.d[i][b]
                    if start <= self.hi[i] and finish <= late[pos + 1]:
                        extra = self.d[a][i] + self.d[i][b] - self.d[a][b]
                        delay = max(0, finish - early[pos + 1])
                        slack = late[pos + 1] - finish
                        rank = (
                            self.rules.construct(extra, delay, slack)
                            if initial
                            else extra
                        )
                        best.append((rank, k, pos, slack))
                    a = b
            if best:
                best.sort()
                return best[:2]
        return []

    def insert(self, routes, owner, i, choice):
        if not choice:
            if len(routes) >= self.fleet:
                return False
            k = len(routes)
            new = self.route([i])
            if new is None:
                return False
            routes.append(new)
        else:
            _, k, pos, _ = choice[0]
            seq = routes[k][0]
            new = self.route(seq[:pos] + [i] + seq[pos:])
            if new is None:
                return False
            routes[k] = new
        owner[i] = k
        return True

    def construct(self):
        routes, owner = [], {}
        for i in sorted(self.ids, key=lambda i: self.hi[i]):
            self.clock()
            if not self.insert(routes, owner, i, self.slots(i, routes, owner, True)):
                raise ValueError("No feasible initial insertion")
        return routes

    def accept(self, improved, loss, threshold, progress, stale):
        return improved or self.rules.acceptance(loss, threshold, progress, stale)

    def count(self, prefix, field, value=1):
        key = prefix + "_" + field
        self.profile[key] = self.profile.get(key, 0) + value

    def measure(self, stage, operation, *args, variant=None):
        started = self.elapsed()
        self.count(stage, "calls")
        if variant is not None:
            self.count(variant, "calls")
        try:
            return operation(*args)
        finally:
            seconds = self.elapsed() - started
            self.count(stage, "seconds", seconds)
            if variant is not None:
                self.count(variant, "seconds", seconds)

    def mark_move(self, name, feasible, improved):
        prefix = "local_" + name
        self.count(prefix, "calls")
        if not feasible:
            self.count(prefix, "failures")
        if improved:
            self.count(prefix, "improvements")

    def record(self, routes, cost):
        """Publish each route-count improvement and report a new compliant best."""
        if len(routes) > self.fleet:
            raise ValueError("Instance vehicle limit exceeded")
        count = len(routes)
        if cost >= self.best_by_vehicles.get(count, float("inf")):
            return False
        solution = [list(route[0]) for route in routes]
        self.clock()
        self.publish(solution)
        self.best_by_vehicles[count] = cost
        if "first_feasible_s" not in self.profile:
            self.profile["first_feasible_s"] = self.elapsed()
        improved = (
            self.vehicle_cap is None or count <= self.vehicle_cap
        ) and cost < self.best_compliant
        if improved:
            self.best_compliant = cost
            self.profile["best_compliant_s"] = self.elapsed()
            self.profile["compliant_improvements"] = (
                self.profile.get("compliant_improvements", 0) + 1
            )
        if cost < self.best_observed:
            self.best_observed = cost
            self.profile["best_observed_s"] = self.elapsed()
            self.profile["observed_improvements"] = (
                self.profile.get("observed_improvements", 0) + 1
            )
        return improved

    def iterate(self):
        current = self.measure("construct", self.construct)
        cost = sum(route[2] for route in current)
        self.profile.update(initial_distance=cost, initial_vehicles=len(current))
        if self.record(current, cost):
            self.count("construct", "improvements")
        start = self.elapsed()
        t0 = -0.005 * cost / log(0.5)
        ratio = log(0.5) / log(0.01)
        weights = [[1.0] * 4, [1.0] * 2]
        stale = 0
        while True:
            self.clock()
            progress = (self.elapsed() - start) / max(1e-9, CUTOFF - start)
            ops = [self.rng.choices(range(len(w)), weights=w)[0] for w in weights]
            destroy = "destroy_" + DESTROY_NAMES[ops[0]]
            repair = "repair_" + REPAIR_NAMES[ops[1]]
            removed = self.measure(
                "destroy", operators.remove, self, current, ops[0], variant=destroy
            )
            built = self.measure(
                "repair",
                operators.rebuild,
                self,
                current,
                removed,
                bool(ops[1]),
                variant=repair,
            )
            reward = 0
            stale += 1
            if built is None:
                self.count("repair", "failures")
                self.count(repair, "failures")
            else:
                trial, affected = built
                for _ in range(self.passes):
                    moved = self.measure(
                        "local", operators.improve, self, trial, affected, progress
                    )
                    self.count("local", "improvements" if moved else "failures")
                    trial = [route for route in trial if route[0]]
                    affected = set(range(len(trial))) if self.passes > 1 else affected
                value = sum(route[2] for route in trial)
                self.clock()
                improved = self.record(trial, value)
                threshold = -t0 * ratio**progress * log(max(self.rng.random(), 1e-15))
                accepted = self.measure(
                    "accept",
                    self.accept,
                    improved,
                    value - cost,
                    threshold,
                    progress,
                    stale,
                )
                if accepted:
                    self.profile["accepted_moves"] = (
                        self.profile.get("accepted_moves", 0) + 1
                    )
                    if value > cost:
                        self.profile["accepted_worse"] = (
                            self.profile.get("accepted_worse", 0) + 1
                        )
                    if value < cost:
                        self.count("accept", "improvements")
                    reward = 8 if improved else 4 if value < cost else 1
                    current, cost = trial, value
                else:
                    self.count("accept", "failures")
                if improved:
                    stale = 0
                    for prefix in ("destroy", destroy, "repair", repair):
                        self.count(prefix, "improvements")
            for weight, index in zip(weights, ops):
                updated = self.rules.selection(weight[index], reward, progress)
                if not isfinite(updated):
                    raise ValueError("Invalid operator weight")
                weight[index] = max(0.1, updated)
            self.profile["iterations"] += 1
            self.profile["stale_iterations"] = stale
            self.profile["max_stale_iterations"] = max(
                self.profile["max_stale_iterations"], stale
            )


def search(parsed, publish, elapsed, seed, vehicle_cap):
    """Run with the host clock and publish eligible snapshots before returning."""
    run = Run(publish, elapsed, seed, vehicle_cap)
    try:
        run.measure("init", run.initialize, parsed)
        run.iterate()
    except Deadline:
        pass
    return run.profile
