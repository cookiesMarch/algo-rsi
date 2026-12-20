"""A fixed PyVRP host. The sandbox can return a policy, never a solution or clock."""

import json
import tempfile
from hashlib import sha256
from pathlib import Path
from time import monotonic, perf_counter_ns

from . import runner, scope

ROOT = Path(__file__).resolve().parents[2] / "examples/projects/gh400"
INPUT = "instance.json"
MANIFEST = "rsi.json"
HASH = "c126593ac2e392a81afb4ef70a8264a7bc7a9ef95e71db0da4354df70329d261"
NS = 10**9
SEED = 42
TARGET = 10366.7


def _read():
    import pyvrp

    data = json.loads((ROOT / INPUT).read_bytes())
    raw = data["vrp"].encode()
    scope.check(sha256(raw).hexdigest() == HASH and data["instance"] == "R1_4_1")
    with tempfile.TemporaryDirectory() as temp:
        path = Path(temp) / "R1_4_1.vrp"
        path.write_bytes(raw)
        return pyvrp.read(path, round_func="dimacs")


def _run(source=None, budgets=(5,)):
    import pyvrp

    class Tracker(pyvrp.IteratedLocalSearchCallbacks):
        def on_start(self, ils):
            self.on_best(ils.initial_solution)

        def on_best(self, best):
            stamp = perf_counter_ns() - start
            if stamp <= cutoff and best.is_feasible():
                for seconds in budgets:
                    if stamp <= seconds * NS and (
                        seconds not in accepted
                        or best.distance() < accepted[seconds][1].distance()
                    ):
                        accepted[seconds] = (stamp, best)

    accepted = {}
    cutoff = max(budgets) * NS
    instance = _read()
    start = perf_counter_ns()
    tracker = Tracker()
    if source is None:
        params = pyvrp.SolveParams(
            ils=pyvrp.IteratedLocalSearchParams(callbacks=tracker)
        )
    else:
        params = _settings(_policy(source, instance), tracker)
    pyvrp.solve(
        instance,
        stop=lambda _: perf_counter_ns() - start >= cutoff,
        seed=SEED,
        params=params,
    )
    end = perf_counter_ns() - start
    observations = {}
    for seconds in budgets:
        stamp, solution = accepted.get(seconds, (0, None))
        routes = (
            []
            if solution is None
            else [
                [a.idx + 1 for a in route if a.is_client()]
                for route in solution.routes()
            ]
        )
        observations[seconds] = {"routes": routes, "elapsed_ns": stamp}
    return observations, end


def matches(files, config):
    if config.get("entry") != "policy.py:solve" or config.get("development") != INPUT:
        return False
    spec = json.loads((ROOT / MANIFEST).read_bytes())
    return all(
        config.get(k) == spec[k]
        for k in ("evaluator", "direction", "targets", "test", "guards")
    ) and all(files.get(k) == (ROOT / k).read_text() for k in (INPUT, "judge.py"))


def _policy(source, instance):
    clients = instance.clients()
    features = {
        "clients": len(clients),
        "capacity": instance.vehicle_type(0).capacity[0] / 10,
        "service": clients[0].service_duration / 10,
        "mean_window": sum(c.tw_late - c.tw_early for c in clients) / len(clients) / 10,
    }
    with tempfile.TemporaryDirectory(dir="/private/tmp") as temp:
        path = Path(temp) / "solver"
        runner._stage(path, {"policy.py": source})
        return runner._execute(path, "policy.py:solve", features, monotonic() + 3)


def _settings(policy, tracker):
    import pyvrp
    from pyvrp import search
    from pyvrp.search import NeighbourhoodParams, PerturbationParams

    check = scope.check
    check(isinstance(policy, dict) and policy.keys() == {"params", "operators"})
    p, ops = policy["params"], policy["operators"]
    allowed = {
        "Relocate1",
        "Relocate2",
        "Relocate3",
        "Swap11",
        "Swap21",
        "Swap22",
        "Swap31",
        "Swap32",
        "Swap33",
        "SwapTails",
    }
    check(
        isinstance(ops, list)
        and 0 < len(ops) <= len(allowed)
        and all(isinstance(op, str) and op in allowed for op in ops)
        and len(set(ops)) == len(ops),
        "搜索算子无效",
    )
    bounds = {
        "num_neighbours": (1, 399),
        "weight_wait_time": (0.0, 100.0),
        "history_length": (1, 100000),
        "num_iters_no_improvement": (1, 10000000),
        "min_perturbations": (1, 100),
        "max_perturbations": (1, 100),
        "solutions_between_updates": (1, 1000000),
        "target_feasible": (0.01, 0.99),
    }
    flags = {"symmetric_proximity", "exhaustive_on_best"}
    check(isinstance(p, dict) and p.keys() == bounds.keys() | flags)
    for name, (low, high) in bounds.items():
        value = p[name]
        types = (int, float) if type(low) is float else (int,)
        check(type(value) in types and low <= value <= high, "参数无效 " + name)
    check(all(type(p[k]) is bool for k in flags))
    check(p["min_perturbations"] <= p["max_perturbations"])

    def fields(*names):
        return {k: p[k] for k in names}

    return pyvrp.SolveParams(
        ils=pyvrp.IteratedLocalSearchParams(
            callbacks=tracker,
            **fields(
                "history_length", "num_iters_no_improvement", "exhaustive_on_best"
            ),
        ),
        penalty=pyvrp.PenaltyParams(
            **fields("solutions_between_updates", "target_feasible")
        ),
        neighbourhood=NeighbourhoodParams(
            **fields("num_neighbours", "weight_wait_time", "symmetric_proximity")
        ),
        perturbation=PerturbationParams(
            **fields("min_perturbations", "max_perturbations")
        ),
        operators=[getattr(search, op) for op in ops],
    )


def report(files, raw, runtime):
    from examples.projects.gh400 import judge

    scope.check(type(runtime) is int and runtime >= 5 * NS)
    result = judge.evaluate(lambda _: raw, json.loads(files[INPUT]))
    result["artifacts"]["benchmark"] = {
        "instance": "R1_4_1",
        "seconds": 5,
        "seed": SEED,
        "dependency": "pyvrp==0.14.0",
        "target": TARGET,
        "elapsed": raw["elapsed_ns"] / NS,
        "runtime_ns": runtime,
    }
    return result


def score(files, candidate):
    observations, runtime = _run(candidate["policy.py"])
    return report(files, observations[5], runtime)


def replay(files, saved):
    """Recheck the recorded solution at its original timestamp, never rerun ILS."""
    scope.check(isinstance(saved, dict) and isinstance(saved.get("artifacts"), dict))
    artifacts = saved["artifacts"]
    if not artifacts and saved.get("valid") is False:
        # A policy error before search has no observations or usable score.
        return {
            "valid": False,
            "score": None,
            "direction": "min",
            "metrics": {},
            "feedback": "运行失败或结果无效",
            "artifacts": {},
        }
    benchmark = artifacts.get("benchmark")
    scope.check(isinstance(benchmark, dict))
    scope.check(type(artifacts.get("elapsed_ns", 0)) is int)
    raw = {
        "routes": artifacts.get("routes", []),
        "elapsed_ns": artifacts.get("elapsed_ns", 0),
    }
    return report(files, raw, benchmark.get("runtime_ns"))
