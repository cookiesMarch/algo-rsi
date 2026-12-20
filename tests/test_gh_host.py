"""The fixed GH400 host and the exported project must score the same routes."""

import json
from pathlib import Path

import pytest

from algo_rsi.projects import gh_host, runner

EXAMPLE = Path(__file__).resolve().parents[1] / "examples/gh400-study"
GREEDY = (EXAMPLE / "greedy.py").read_text()


def _instance():
    # Customers share a point sqrt(2) from the depot. Round down to 1.4,
    # wait until 2, serve 10 clients and return at 13.4 on each route.
    return "\n".join(
        [
            "NAME : Synthetic",
            "TYPE : CVRPTW",
            "DIMENSION : 401",
            "VEHICLES : 100",
            "CAPACITY : 10",
            "SERVICE_TIME : 1",
            "EDGE_WEIGHT_TYPE : EUC_2D",
            "NODE_COORD_SECTION",
            "1 0 0",
            *(f"{i} 1 1" for i in range(2, 402)),
            "DEMAND_SECTION",
            "1 0",
            *(f"{i} 1" for i in range(2, 402)),
            "TIME_WINDOW_SECTION",
            "1 0 14",
            *(f"{i} 2 11" for i in range(2, 402)),
            "DEPOT_SECTION",
            "1",
            "-1",
            "EOF",
        ]
    )


@pytest.fixture(scope="module")
def observation():
    return gh_host.solve("greedy", GREEDY, _instance(), 3)


def test_host_and_exported_judge_agree(observation):
    assert 0 < observation["elapsed_ns"] <= observation["runtime_ns"] <= 3 * 10**9
    result = gh_host.verify(_instance(), observation, 3)
    assert result["valid"] and result["score"] == 112
    assert result["metrics"] == {"distance": 112, "vehicles": 40, "customers": 400}
    assert result["artifacts"]["feasibility"]["passed"]
    cases = [{"name": name, "raw": _instance()} for name in ("first", "second")]
    files = {
        "dev.json": json.dumps(cases),
        "solver.py": GREEDY,
        "judge.py": (EXAMPLE / "judge.py").read_text(),
    }
    exported = runner.evaluate(
        files, "solver.py:solve", "judge.py:evaluate", "dev.json", "min"
    )
    assert exported["valid"] and exported["score"] == 224
    assert exported["metrics"]["vehicles"] == 80
    assert [case["routes"] for case in exported["artifacts"]["cases"]] == [
        observation["routes"],
        observation["routes"],
    ]


@pytest.mark.parametrize(
    "before,after,reason",
    [
        ("VEHICLES : 100", "VEHICLES : 39", "车辆数"),
        ("CAPACITY : 10", "CAPACITY : 9", "超载"),
        ("2 11", "2 10", "服务时间窗"),
        ("1 0 14", "1 0 13", "回仓超时"),
    ],
)
def test_route_replay_checks_original_data(observation, before, after, reason):
    result = gh_host.verify(_instance().replace(before, after), observation, 3)
    assert not result["valid"] and result["score"] is None
    assert reason in result["feedback"]


def test_replay_rejects_bad_evidence(observation):
    routes = observation["routes"]
    late = 3 * 10**9 + 1
    for patch in [
        {"routes": routes[1:]},
        {"routes": routes + [routes[0]]},
        {"routes": [[True]] + routes},
        {"routes": [[], *routes]},
        {"routes": [[401]]},
        {"elapsed_ns": late, "runtime_ns": late},
        {"elapsed_ns": 0},
        {"runtime_ns": 0},
    ]:
        result = gh_host.verify(_instance(), {**observation, **patch}, 3)
        assert not result["valid"] and result["score"] is None
        assert not result["artifacts"]["feasibility"]["passed"]


def test_solver_cannot_supply_score_or_clock():
    fake = 'def solve(request): return {"score": 0, "elapsed_ns": 0, "routes": []}'
    observed = gh_host.solve("greedy", fake, _instance(), 3)
    assert observed["elapsed_ns"] > 0
    assert not gh_host.verify(_instance(), observed, 3)["valid"]


def test_staging_counts_against_search_clock(monkeypatch, observation):
    clock = iter([0, 3_000_000_001, 3_000_000_002])
    monkeypatch.setattr(gh_host, "perf_counter_ns", lambda: next(clock))
    monkeypatch.setattr(
        runner, "_execute", lambda *args, **kwargs: observation["routes"]
    )
    late = gh_host.solve("greedy", GREEDY, _instance(), 3)
    assert not gh_host.verify(_instance(), late, 3)["valid"]


def test_seed_at_module_load_matches_declared_input():
    source = """import random
value = random.random()
def solve(payload):
    return [payload["seed"], value]
"""
    observed = gh_host.solve("greedy", source, _instance(), 3)
    assert observed["routes"] == [42, 0.6394267984578837]
