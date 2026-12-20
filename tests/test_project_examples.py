"""Exercise the standalone samples without sharing solver modules between projects."""

import json
import runpy
import subprocess
import sys
import tomllib
from pathlib import Path

import pytest

from algo_rsi.projects import scope

EXAMPLES = Path(__file__).resolve().parents[1] / "examples" / "projects"


def evaluator(name):
    return runpy.run_path(str(EXAMPLES / name / "judge.py"))["evaluate"]


def solve(name, payload):
    result = subprocess.run(
        [
            sys.executable,
            "-BES",
            "-c",
            "import json, sys, solver; print(json.dumps(solver.solve(json.load(sys.stdin)), allow_nan=False))",
        ],
        cwd=EXAMPLES / name,
        input=json.dumps(payload),
        capture_output=True,
        text=True,
        timeout=5,
        check=True,
    )
    return json.loads(result.stdout)


@pytest.mark.parametrize("name", ["vrptw", "forecast", "inventory"])
def test_standalone_project(name):
    files = scope.directory(EXAMPLES / name)
    config = scope.inspect(files)["config"]
    scope.validate(files, config)
    assert tomllib.loads(files["pyproject.toml"])["project"]["dependencies"] == []
    assert config["entry"] == "solver.py:solve"
    assert config["evaluator"] == "judge.py:evaluate"
    assert len(config["targets"]) == 2
    assert all(target.startswith("solver.py#block:") for target in config["targets"])
    dev, test = (json.loads(files[config[key]]) for key in ("development", "test"))
    for data in (dev, test):
        result = evaluator(name)(lambda payload: solve(name, payload), data)
        assert result["valid"] is True
        assert result["score"] > 0
        assert result["direction"] == config["direction"] == "min"
        assert config["guards"].keys() <= result["metrics"].keys()
        assert all(type(v) in (float, int) for v in result["metrics"].values())
        assert result["feedback"] and result["artifacts"]
        json.dumps(result, allow_nan=False)
        invalid = evaluator(name)(lambda payload: None, data)
        assert invalid["valid"] is False and invalid["score"] is None


def test_delivery_rechecks_routes_and_waits():
    judge = evaluator("vrptw")
    data = {
        "capacity": 3,
        "return_by": 9,
        "service": 1,
        "customers": [
            {"x": 2, "y": 0, "demand": 1, "ready": 3, "due": 3},
            {"x": 3, "y": 0, "demand": 2, "ready": 1, "due": 5},
        ],
    }
    route = [[0, 1]]
    result = judge(lambda _: route, data)
    assert result["metrics"] == {"vehicles": 1, "distance": 6, "waiting": 1}
    assert result["score"] == 56
    for bad in ([[0]], [[0], [0, 1]], [[0, 2]], [[1, 0]], [[False, 1]], [[], [0, 1]]):
        assert not judge(lambda _, bad=bad: bad, data)["valid"]
    for restriction in ({"capacity": 2}, {"return_by": 8}):
        assert not judge(lambda _: route, data | restriction)["valid"]


def test_forecast_only_trains_on_the_visible_prefix():
    judge = evaluator("forecast")
    data = {"horizon": 2, "series": {"A": [1, 2, 3, 4, 5, 6, 7, 8]}}
    calls = []

    def predict(payload):
        calls.append(payload)
        return {"A": [4, 6]}

    result = judge(predict, data)
    assert calls == [
        {"horizon": 2, "history": {"A": [1, 2, 3, 4]}},
        {"horizon": 2, "history": {"A": [1, 2, 3, 4, 5, 6]}},
    ]
    assert result["score"] == pytest.approx(100 * 6 / 26, abs=1e-5)
    assert result["metrics"]["mae"] == 1.5
    for bad in (
        {},
        {"A": [0]},
        {"A": [0, -1]},
        {"A": [0, True]},
        {"A": [0, float("inf")]},
    ):
        assert not judge(lambda _, bad=bad: bad, data)["valid"]


def test_inventory_carries_stock_and_receives_orders_next_period():
    judge = evaluator("inventory")
    data = {
        "history": [3, 2],
        "initial": 4,
        "capacity": 6,
        "demand": [3, 6, 2],
        "holding_cost": 1,
        "lost_cost": 7,
        "order_cost": 2,
    }

    def policy(payload):
        assert payload == {"history": [3, 2], "capacity": 6}
        return {"reorder": 1, "target": 5}

    result = judge(policy, data)
    assert result["artifacts"]["closing"] == [1, 0, 3]
    assert result["artifacts"]["purchases"] == [4, 5, 0]
    assert result["metrics"]["lost"] == 1
    assert result["metrics"]["orders"] == 2
    assert result["score"] == 4 + 7 + 4
    for reorder, target in [(-1, 2), (3, 2), (0, 7), (True, 4), (0, 1.5)]:
        output = {"reorder": reorder, "target": target}
        invalid = judge(lambda _, output=output: output, data)
        assert not invalid["valid"]
