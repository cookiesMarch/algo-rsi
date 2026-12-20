import importlib
import json
import math
import sys
from hashlib import sha256
from pathlib import Path

import pytest

EXAMPLES = Path(__file__).resolve().parents[1] / "examples"
E = EXAMPLES / "gh1000-e"
C = EXAMPLES / "gh1000-c-distance"


@pytest.fixture
def modules(monkeypatch):
    monkeypatch.syspath_prepend(str(E))
    with monkeypatch.context() as patch:
        names = ("algorithm", "operators", "policy", "judge")
        for name in names:
            # Save even missing modules so the fixture restores the module cache.
            patch.setitem(sys.modules, name, sys.modules.get(name))
            del sys.modules[name]
        yield importlib.import_module("algorithm"), importlib.import_module("judge")


def read_cases(folder, name):
    return json.loads((folder / (name + ".json")).read_text())


def tiny_case():
    return (
        {"SERVICE_TIME": "1", "VEHICLES": "3", "CAPACITY": "4"},
        [[0, 0], [1, 0], [3, 0], [5, 0], [9, 0]],
        [[0, 100]] * 5,
        [[0], [1], [2], [1], [2]],
    )


def test_frozen_inputs(modules):
    _, judge = modules
    assert (E / "judge.py").read_bytes() == (C / "judge.py").read_bytes()
    assert (E / "dev.json").read_bytes() == (C / "dev.json").read_bytes()
    dev = read_cases(E, "dev")
    holdout = read_cases(E, "test")
    previous = read_cases(C, "test")
    assert len(dev) == len(holdout) == 6
    assert {r["name"].split("_")[0] for r in holdout} == {
        "C1",
        "C2",
        "R1",
        "R2",
        "RC1",
        "RC2",
    }
    rows = [*dev, *holdout, *previous]
    assert len({row["raw"].split("\n", 1)[1] for row in rows}) == len(rows)
    sources = json.loads((E / "sources.json").read_text())
    for row in [*dev, *holdout]:
        assert sha256(row["raw"].encode()).hexdigest() == row["sha256"]
        assert sources["sha256"][row["name"]] == row["sha256"]
        assert len(judge.parse(row)[1]) == 1001


def test_record_keeps_improvement_below_observed_vehicle_count(modules):
    algorithm, _ = modules
    snapshots = []
    run = algorithm.Run(snapshots.append, lambda: 0.01, 42, 1)
    run.initialize(tiny_case())

    one_route = [run.route([1, 2, 3])]
    assert run.record(one_route, 100)
    assert not run.record([run.route([1]), run.route([2, 3])], 60)
    assert run.best_observed == 60
    assert run.best_compliant == 100
    assert run.record(one_route, 80)  # Better compliant route, same observed best.
    assert not run.record(
        one_route, 90
    )  # Worse for this route count and not published.
    assert run.best_compliant == 80
    assert run.best_observed == 60
    assert [len(snapshot) for snapshot in snapshots] == [1, 2, 1]
    assert (
        run.profile["compliant_improvements"]
        == run.profile["observed_improvements"]
        == 2
    )


def test_empty_local_remnant_and_bad_route(modules):
    algorithm, _ = modules
    run = algorithm.Run(lambda routes: None, lambda: 0, 42, None)
    run.initialize(tiny_case())
    assert run.route([]) == ([], 0, 0, [], [])
    assert run.route([1, 2, 3, 4]) is None
    short = run.route([1])
    long = run.route([2, 3])
    candidates = [short, long]
    assert algorithm.operators.improve(run, candidates, {0, 1}, 0.0)
    assert sorted(i for route in candidates for i in route[0]) == [1, 2, 3]


def test_search_publishes_complete_profiles_inside_budget(modules):
    algorithm, _ = modules
    clock = 0
    snapshots = []

    def elapsed():
        nonlocal clock
        clock += 0.001
        return clock

    def publish(routes):
        snapshots.append((clock, routes))

    profile = algorithm.search(tiny_case(), publish, elapsed, 42, 2)
    assert snapshots
    for stamp, routes in snapshots:
        assert stamp < algorithm.CUTOFF
        assert all(routes)
        assert sorted(i for route in routes for i in route) == [1, 2, 3, 4]
    assert profile["iterations"] > 0
    assert profile["construct_calls"] == 1
    assert profile["repair_calls"] == profile["destroy_calls"]
    assert (
        profile["repair_cheapest_calls"] + profile["repair_regret_calls"]
        == profile["repair_calls"]
    )
    assert profile["accept_calls"] > 0
    assert 0 <= profile["stale_iterations"] <= profile["max_stale_iterations"]
    assert len(profile) <= 96
    assert all(math.isfinite(value) and value >= 0 for value in profile.values())
    assert profile["initial_vehicles"] == 2
    assert profile["best_compliant_s"] < algorithm.CUTOFF
