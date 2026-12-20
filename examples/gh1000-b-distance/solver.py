"""Trusted local trials only. ILS decision points adapted from PyVRP 0.14.0 (MIT)."""

import hashlib
import tempfile
from pathlib import Path
from time import perf_counter_ns

import policy
import pyvrp
from pyvrp.RingBuffer import RingBuffer
from pyvrp.search import LocalSearch, PerturbationManager, compute_neighbours
from pyvrp.Statistics import Statistics

CUTOFF_NS = 5_000_000_000
SEED = 42


def read_instance(row):
    raw = row["raw"].encode()
    if hashlib.sha256(raw).hexdigest() != row["sha256"]:
        raise ValueError("实例摘要错误")
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "case.vrp"
        path.write_bytes(raw)
        data = pyvrp.read(path, round_func="dimacs")
    if data.num_clients != 1000:
        raise ValueError("客户数错误")
    return data


def routes(solution):
    return [[a.idx + 1 for a in route if a.is_client()] for route in solution.routes()]


class Observer(pyvrp.IteratedLocalSearchCallbacks):
    def __init__(self, start, limit=None):
        self.start, self.limit = start, limit
        self.best = None
        self.trace = []
        self.iterations = 0

    def on_start(self, ils):
        self.on_best(ils.initial_solution)

    def on_best(self, best):
        stamp = perf_counter_ns() - self.start
        if self.limit is None and stamp > CUTOFF_NS:
            return
        if best.is_feasible() and (
            self.best is None or best.distance() < self.best.distance()
        ):
            self.best = best
            self.trace.append([stamp, best.distance(), len(best.routes())])

    def on_iteration(self, *args):
        self.iterations += 1

    def stop(self, _):
        if self.limit is not None:
            return self.iterations >= self.limit
        return perf_counter_ns() - self.start >= CUTOFF_NS


def search(data, observer, seed, rules):
    params = rules.configure(data, observer)
    cfg = params.ils
    rng = pyvrp.RandomNumberGenerator(seed=seed)
    ls = LocalSearch(
        data,
        rng,
        compute_neighbours(data, params.neighbourhood),
        PerturbationManager(params.perturbation),
    )
    for operator in rules.operators(data, params):
        ls.add_operator(operator(data))
    pm = pyvrp.PenaltyManager(params.penalty.midpoint_penalties(data), params.penalty)
    initial = ls(
        pyvrp.Solution.make_random(data, rng), pm.max_cost_evaluator(), exhaustive=True
    )
    current = best = initial
    history = RingBuffer(cfg.history_length)
    stats = Statistics()
    stale = 0
    observer.on_best(initial)
    costs = pm.cost_evaluator()
    while not observer.stop(costs.cost(best)):
        iteration = observer.iterations + 1
        if rules.restart(stale, iteration, cfg):
            history.clear()
            current, stale = best, 0
        costs = pm.cost_evaluator()
        candidate = rules.explore(ls, current, best, costs, stale, iteration)
        pm.register(candidate)
        stale += 1
        if costs.cost(candidate) < costs.cost(best):
            best, stale = candidate, 0
            if cfg.exhaustive_on_best:
                candidate = ls(candidate, costs, exhaustive=True)
                if candidate.is_feasible():
                    best = candidate
            observer.on_best(best)
        prev = history.peek()
        late = costs.penalised_cost(initial if prev is None else prev)
        new = costs.penalised_cost(candidate)
        now = costs.penalised_cost(current)
        if rules.accept(new, now, late, stale, iteration):
            current, now = candidate, new
        if now < late or prev is None:
            history.append(current)
        else:
            history.skip()
        stats.collect(current, candidate, best, costs)
        observer.on_iteration(current, candidate, best, costs)


def run(data, seed=SEED, rules=policy, iterations=None):
    start = perf_counter_ns()
    obs = Observer(start, iterations)
    if rules is None:
        opts = pyvrp.SolveParams(ils=pyvrp.IteratedLocalSearchParams(callbacks=obs))
        pyvrp.solve(data, stop=obs.stop, seed=seed, params=opts)
    else:
        search(data, obs, seed, rules)
    elapsed = perf_counter_ns() - start
    return {
        "routes": routes(obs.best) if obs.best is not None else [],
        "trace": obs.trace,
        "elapsed_ns": elapsed,
        "iterations": obs.iterations,
        "fixed_iterations": iterations,
        "seed": seed,
    }


def solve(payload):
    return run(
        read_instance(payload), rules=None if payload.get("original") else policy
    )
