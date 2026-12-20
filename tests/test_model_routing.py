"""Host-only routing. No test in this module makes a model request."""

from collections import Counter

import pytest

from algo_rsi.agent import routing
from algo_rsi.custom import workspace
from algo_rsi.server import Problem, Workspace

TERRA = "gpt-6.1-terra"
SOL = "gpt-6.2-sol"


def test_default_mixture_and_replay(monkeypatch):
    monkeypatch.delenv(routing.ENV, raising=False)
    monkeypatch.setattr(routing, "randbits", lambda bits: 123)
    policy = routing.snapshot()
    assert policy == {"version": 1, "seed": 123, "weights": {TERRA: 90, SOL: 10}}
    sequence = [routing.pick(policy, i) for i in range(1, 1001)]
    assert 65 <= Counter(sequence)[SOL] <= 135
    assert set(sequence) == {TERRA, SOL}
    monkeypatch.setenv(routing.ENV, "gpt-6.2-astra")
    assert routing.snapshot()["weights"] == {"gpt-6.2-astra": 1}
    assert routing.pick(routing.snapshot(), 5) == "gpt-6.2-astra"
    reordered = policy | {"weights": {SOL: 10, TERRA: 90}}
    assert [routing.pick(reordered, i) for i in range(1, 1001)] == sequence
    monkeypatch.setenv(routing.ENV, f"{SOL}:7, {TERRA}:3")
    assert routing.snapshot()["weights"] == {SOL: 7, TERRA: 3}


@pytest.mark.parametrize(
    "setting",
    [
        "",
        " ",
        "gpt-x:1,gpt-x:2",
        "gpt-x:0",
        "gpt-x:-1",
        "gpt-x:2.5",
        "gpt-x:3,",
        "gpt-x:1,gpt-y",
        "--new-flag",
        "gpt-x:9999999999",
        "gpt-x:01",
        "gpt-x:-2,gpt-y:3",
        "gpt-x:1:2",
        "gpt-x:1\n--config",
    ],
)
def test_invalid_settings_never_silently_fall_back(monkeypatch, setting):
    monkeypatch.setenv(routing.ENV, setting)
    with pytest.raises(ValueError, match="模型"):
        routing.snapshot()


@pytest.mark.parametrize(
    "edit",
    [
        {"weights": {}},
        {"weights": {"gpt-x": True}},
        {"seed": True},
        {"version": True},
        {"version": 2},
        {"seed": -1},
        {"extra": "bad"},
    ],
)
def test_archive_requires_exact_version_and_types(monkeypatch, edit):
    monkeypatch.delenv(routing.ENV, raising=False)
    with pytest.raises(ValueError):
        routing.validate(routing.snapshot() | edit)


def test_cannot_override_models_from_browser(tmp_path, monkeypatch):
    app = Workspace(tmp_path / "repo", tmp_path / "data", None)
    monkeypatch.setenv(routing.ENV, TERRA)
    data = workspace.samples()["sample"]
    with pytest.raises(Problem):
        app.write("/api/custom/plan", data | {"modelPolicy": routing.snapshot()})
    monkeypatch.setenv(routing.ENV, "gpt-x:-1")
    with pytest.raises(Problem, match="模型"):
        app.write("/api/custom/plan", data)
    assert not app.uploads.pending
