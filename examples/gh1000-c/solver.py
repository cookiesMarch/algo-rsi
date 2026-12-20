"""Standard-library ALNS. Run only trusted local code or use the product's sandbox."""

import itertools
from math import isfinite, isqrt, log
from random import Random
from time import perf_counter_ns

import original_policy
import policy

SEED = 42
CUTOFF_NS = 5_000_000_000


class Deadline(Exception):
    pass


class Run:
    def __init__(self, parsed, rules):
        head, coords, windows, demands = parsed
        self.rules = rules
        self.started = perf_counter_ns()
        self.end = self.started + CUTOFF_NS
        self.rng = Random(SEED)
        self.service = int(head["SERVICE_TIME"]) * 10
        self.cap = int(head["CAPACITY"])
        self.fleet = int(head["VEHICLES"])
        self.qty = [v[0] for v in demands]
        self.lo = [10 * a for a, b in windows]
        self.hi = [10 * b for a, b in windows]
        self.ids = list(range(1, len(coords)))
        k, self.lower, self.upper, self.passes = rules.parameters(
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
            dist = [isqrt(100 * ((x - u) ** 2 + (y - v) ** 2)) for u, v in coords]
            self.d.append(dist)
            if i:
                self.near.append(
                    [
                        j
                        for j in sorted(self.ids, key=dist.__getitem__)[: k + 1]
                        if j != i
                    ][:k]
                )
        self.scale = max(1, max(map(max, self.d)))
        self.trace = []
        self.iterations = 0
        self.best = []
        self.best_cost = float("inf")

    def clock(self):
        if perf_counter_ns() >= self.end:
            raise Deadline

    def route(self, nodes):
        """Return immutable-by-convention route with earliest/latest start envelopes."""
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
        for i in sorted(self.ids, key=self.hi.__getitem__):
            self.clock()
            if not self.insert(routes, owner, i, self.slots(i, routes, owner, True)):
                raise ValueError("No feasible initial insertion")
        return routes

    def remove(self, routes, op):
        rng = self.rng
        q = min(rng.randint(self.lower, self.upper), len(self.ids))
        if op == 0:
            return set(rng.sample(self.ids, q))
        if op == 1:
            savings = []
            for seq, *_ in routes:
                for a, i, b in zip([0] + seq, seq, seq[1:] + [0]):
                    savings.append((self.d[a][i] + self.d[i][b] - self.d[a][b], i))
            return {i for _, i in sorted(savings, reverse=True)[:q]}
        if op == 2:
            s = rng.choice(self.ids)

            def related(i):
                space = self.d[s][i] / self.scale
                tw = abs(self.lo[s] + self.hi[s] - self.lo[i] - self.hi[i]) / (
                    2 * max(1, self.hi[0])
                )
                return self.rules.destroy(
                    space, tw, abs(self.qty[i] - self.qty[s]) / self.cap
                )

            return set(sorted(self.ids, key=related)[:q])
        order = [i for route in routes for i in route[0]]
        pos = rng.randrange(len(order))
        return set((order + order)[pos : pos + q])

    def rebuild(self, current, removed, regret):
        routes = []
        affected = set()
        for r in current:
            if removed.isdisjoint(r[0]):
                routes.append(r)
                continue
            rest = [i for i in r[0] if i not in removed]
            if rest:
                affected.add(len(routes))
                routes.append(self.route(rest))
        owner = {i: k for k, r in enumerate(routes) for i in r[0]}
        while removed:
            self.clock()
            options = []
            for i in sorted(removed):
                slots = self.slots(i, routes, owner, False)
                extra = slots[0][0] if slots else 2 * self.d[0][i]
                difference = slots[1][0] - extra if len(slots) > 1 else 0
                key = self.rules.repair(
                    extra,
                    difference,
                    len(slots) < 2,
                    regret,
                    slots[0][3] if slots else 0,
                )
                options.append((key, i, slots))
            _, i, slots = min(options)
            if not self.insert(routes, owner, i, slots):
                return None
            removed.remove(i)
            affected.add(owner[i])
        return routes, affected

    def improve(self, routes, affected, progress):
        def accept(move, old, new):
            return self.rules.local_search(move, old, new, progress)

        for k in sorted(affected):
            self.clock()
            r = routes[k]
            seq = r[0]
            for i in range(len(seq)):
                for j in range(i + 1, len(seq)):
                    a, b = seq[i], seq[j]
                    if b not in self.near[a]:
                        continue
                    alt = self.route(seq[:i] + seq[i : j + 1][::-1] + seq[j + 1 :])
                    if alt and accept(2, r[2], alt[2]):
                        routes[k] = alt
                        return
            for m in sorted(affected):
                if k == m:
                    continue
                other = routes[m][0]
                old = r[2] + routes[m][2]
                for i, a in enumerate(seq):
                    near = self.near[a]
                    for j, b in enumerate(other):
                        if b not in near:
                            continue
                        for move in (0, 1):
                            left = self.route(
                                seq[:i] + ([b] if move else []) + seq[i + 1 :]
                            )
                            if left is None:
                                continue
                            right = self.route(other[:j] + [a] + other[j + move :])
                            if right and accept(move, old, left[2] + right[2]):
                                routes[k], routes[m] = left, right
                                return

    def record(self, routes, cost):
        if cost >= self.best_cost:
            return False
        result = [r[0] for r in routes]
        stamp = perf_counter_ns()
        if stamp >= self.end:
            raise Deadline
        self.trace.append([stamp - self.started, cost, len(result)])
        self.best_cost, self.best = cost, result
        return True

    def iterate(self):
        current = self.construct()
        cost = sum(r[2] for r in current)
        self.record(current, cost)
        start = perf_counter_ns()
        t0 = -0.005 * cost / log(0.5)
        ratio = log(0.5) / log(0.01)
        weights = [[1.0] * 4, [1.0] * 2]
        stale = 0
        while True:
            self.clock()
            progress = (perf_counter_ns() - start) / max(1, self.end - start)
            ops = [self.rng.choices(range(len(w)), weights=w)[0] for w in weights]
            built = self.rebuild(current, self.remove(current, ops[0]), bool(ops[1]))
            reward = 0
            stale += 1
            if built:
                trial, affected = built
                for _ in range(self.passes):
                    self.improve(trial, affected, progress)
                    trial = [r for r in trial if r[0]]
                    affected = set(range(len(trial))) if self.passes > 1 else affected
                value = sum(r[2] for r in trial)
                self.clock()
                improved = self.record(trial, value)
                threshold = -t0 * ratio**progress * log(max(self.rng.random(), 1e-15))
                if improved or self.rules.acceptance(
                    value - cost, threshold, progress, stale
                ):
                    reward = 8 if improved else 4 if value < cost else 1
                    current, cost = trial, value
                if improved:
                    stale = 0
            for w, index in zip(weights, ops):
                updated = self.rules.selection(w[index], reward, progress)
                if not isfinite(updated):
                    raise ValueError("Invalid operator weight")
                w[index] = max(0.1, updated)
            self.iterations += 1

    def execute(self):
        try:
            self.iterate()
        except Deadline:
            pass
        return {
            "routes": self.best,
            "trace": self.trace,
            "iterations": self.iterations,
            "elapsed_ns": perf_counter_ns() - self.started,
            "fixed_iterations": None,
            "seed": SEED,
        }


def solve(payload):
    from judge import parse

    rules = original_policy if payload.get("original") else policy
    return Run(parse(payload), rules).execute()
