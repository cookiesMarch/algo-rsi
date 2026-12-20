"""Check the GH400 judge with invented coordinates and routes, no solver."""

import json
from hashlib import sha256
from pathlib import Path

import pytest

from examples.projects.gh400 import judge

DEADLINE = 5_000_000_000


@pytest.fixture
def instance(monkeypatch):
    def build(*, home=45, demand=50, last=33):
        # Each route waits until 3, then serves at 3, 13, 23 and 33.
        # Floor sqrt(2) to 1.4 on both legs. Return to the depot at 44.4.
        raw = [
            "NAME : R1_4_1",
            "TYPE : CVRPTW",
            "DIMENSION : 401",
            "VEHICLES : 100",
            "CAPACITY : 200",
            "SERVICE_TIME : 10",
            "EDGE_WEIGHT_TYPE : EUC_2D",
            "NODE_COORD_SECTION",
            "1 0 0",
            *(f"{n} 1 1" for n in range(2, 402)),
            "DEMAND_SECTION",
            "1 0",
            *(f"{n} {demand}" for n in range(2, 402)),
            "TIME_WINDOW_SECTION",
            f"1 0 {home}",
            *(f"{n} 3 {last}" for n in range(2, 402)),
            "DEPOT_SECTION",
            "1",
            "-1",
            "EOF",
        ]
        text = "\n".join(raw)
        monkeypatch.setattr(judge, "SHA256", sha256(text.encode()).hexdigest())
        return {"instance": "R1_4_1", "vrp": text}

    return build


@pytest.fixture
def answer():
    routes = [list(range(n, n + 4)) for n in range(1, 401, 4)]
    return {"routes": routes, "elapsed_ns": DEADLINE, "score": 0, "valid": True}


def test_recompute_distance_and_service_windows(instance, answer):
    data = instance()
    result = judge.evaluate(lambda _: answer, data)
    assert result["valid"] and result["score"] == 280.0
    assert result["direction"] == "min"
    assert result["metrics"]["vehicles"] == 100
    assert result["artifacts"]["feasibility"]["passed"]
    assert result["artifacts"]["routes"] == answer["routes"]
    assert result["artifacts"]["elapsed_ns"] == DEADLINE
    for change in [{"home": 44}, {"demand": 51}, {"last": 32}]:
        invalid = judge.evaluate(lambda _: answer, instance(**change))
        assert not invalid["valid"] and invalid["score"] is None
        assert not invalid["artifacts"]["feasibility"]["passed"]


def test_deadline_is_not_solver_controlled(instance, answer):
    data = instance()
    for stamp in [0, -1, False, 1.0, DEADLINE + 1]:
        answer.update(elapsed_ns=stamp, budget_ns=3 * DEADLINE)
        assert not judge.evaluate(lambda _: answer, data)["valid"]
    assert judge.replay(data, answer, 3 * DEADLINE)["valid"]


def test_reject_malformed_missing_or_duplicate_visits(instance, answer):
    data = instance()
    rest = answer["routes"][1:]
    for first in [[], [1, 2, 3], [1, 2, 3, 1], [True, 2, 3, 4], [0], [401], None]:
        answer["routes"] = [first, *rest]
        assert not judge.evaluate(lambda _: answer, data)["valid"]
    for garbage in [None, {}, {"routes": []}, answer | {"routes": [[1]] * 101}]:
        assert not judge.evaluate(lambda _, v=garbage: v, data)["valid"]


def test_input_bound_before_search(instance, answer):
    data = instance()
    for change in [{"instance": "other"}, {"vrp": data["vrp"] + " "}]:
        with pytest.raises(ValueError):
            judge.evaluate(lambda _: pytest.fail("modified data"), data | change)
        with pytest.raises(ValueError):
            judge.replay(data | change, answer, DEADLINE)


def test_bundled_source_and_public_customer_numbering():
    data = json.loads(Path(judge.__file__).with_name("instance.json").read_bytes())
    rejected = judge.evaluate(lambda _: {"routes": [[1]], "elapsed_ns": 1}, data)
    assert not rejected["valid"] and "399" in rejected["feedback"]
