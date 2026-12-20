"""Offline checks for the two registered GH1000 total-distance inputs."""

from importlib import import_module
from pathlib import Path

import pytest

from algo_rsi.experiment.records import digest
from algo_rsi.projects import scope

EXAMPLES = Path(__file__).resolve().parents[1] / "examples"
FROZEN = {
    "b": "200c7d3d3d0e819b18d7c13e822f3c549ec244be85ef5c89d6a6e58b3132ed94",
    "c": "4e52f976301c7b645b24c74b463d2e0f2d02e772b64d518b3e9c088eee75cb92",
}


@pytest.mark.parametrize("study", FROZEN)
def test_distance_registration_preserves_frozen_inputs(study):
    original = scope.directory(EXAMPLES / f"gh1000-{study}")
    distance = scope.directory(EXAMPLES / f"gh1000-{study}-distance")
    assert digest(original) == FROZEN[study]
    assert distance.keys() == original.keys()
    assert {name for name in distance if distance[name] != original[name]} == {
        "rsi.json",
        "judge.py",
        "README.md",
    }
    previous_config = scope.manifest(original)
    updated_config = scope.manifest(distance)
    assert updated_config.keys() == previous_config.keys()
    assert {
        name for name in updated_config if updated_config[name] != previous_config[name]
    } == {"title", "direction", "goal"}
    assert updated_config["direction"] == "min"
    assert scope.preview(distance, updated_config) == scope.preview(
        original, previous_config
    )
    assert (
        distance["judge.py"]
        == (EXAMPLES / "gh1000-b-distance" / "judge.py").read_bytes().decode()
    )


def _rows(distances, vehicles):
    return [
        {"name": str(i), "seed": 42, "distance": distance, "vehicles": count}
        for i, (distance, count) in enumerate(zip(distances, vehicles, strict=True))
    ]


@pytest.mark.parametrize(
    ("distances", "vehicles", "score", "retained", "violations"),
    [
        ([5.1, 1100.2, 10.1, 10.2, 10.3, 10.4], [2] * 6, 1146.3, False, []),
        ([15.1, 980.2, 10.1, 10.2, 10.3, 10.4], [2] * 6, 1036.3, True, []),
        ([15.1, 980.2, 10.1, 10.2, 10.3, 10.4], [1, 3, 2, 2, 2, 2], None, False, ["1"]),
        ([10.1, 1000.2, 10.1, 10.2, 10.3, 10.4], [2] * 6, 1051.3, False, []),
    ],
)
def test_distance_uses_absolute_total_and_enforces_vehicles_per_case(
    monkeypatch, distances, vehicles, score, retained, violations
):
    judge = import_module("examples.gh1000-b-distance.judge")
    base = _rows([10.1, 1000.2, 10.1, 10.2, 10.3, 10.4], [2] * 6)
    rows = _rows(distances, vehicles)
    monkeypatch.setattr(judge, "check", lambda case, result: result)

    def run(payload):
        data = base if payload.get("original") else rows
        return data[int(payload["name"])]

    result = judge.evaluate(run, [{"name": row["name"]} for row in base])
    comparison = result["artifacts"]["comparison"]
    assert result["direction"] == "min"
    assert result["score"] == score
    assert result["valid"] is (not violations)
    assert comparison["baselineDistance"] == 1051.3
    assert comparison["retain"] is retained
    assert comparison["vehicleBreaches"] == violations
    if score == 1146.3:
        assert result["metrics"]["meanGainPct"] > 0
    if retained:
        assert result["metrics"]["meanGainPct"] < 0
