"""Local Codex CLI double, real OpenEvolve controller, database and scoring."""

import json

import pytest
from test_custom_engine import BASE, INVALID, LOWER, TIE, solve

from algo_rsi.custom import engine
from algo_rsi.custom.islands import Search
from algo_rsi.custom.strategy import PRESETS

pytest_plugins = ("test_custom_engine",)

MULTI = dict(
    PRESETS["standard"],
    islands=2,
    archive=3,
    iterations=5,
    exploration=0,
    exploitation=100,
    weighted=0,
    migrationInterval=2,
    seed=2,
)


@pytest.fixture
def search(run):
    def launch(*sources, strategy=MULTI, limit=12, **overrides):
        ending = []
        best, events = run(
            *sources,
            policy="search",
            strategy=strategy,
            limit=limit,
            on_stop=lambda *args: ending.append(args),
            **overrides,
        )
        ((reason, elapsed),) = ending
        assert elapsed >= (events[-1]["elapsed"] if events else 0)
        return best, events, reason

    return launch


def test_search_across_islands_replays_selected_elites(search):
    sources = [solve(str(n)) for n in [1, 2, 0, -2, -3]]
    winner, events, reason = search(*sources)
    assert reason == "iterations"
    assert winner == sources[2]
    assert [e["island"] for e in events] == [1, 2, 1, 2, 1]
    assert [e["best"] for e in events] == ["P01", "P01", "P03", "P03", "P03"]
    assert events[1]["parent"] == "P00"
    assert events[1]["verdict"] == "rejected"  # Beats parent but not global best.
    assert events[-1]["elites"] == ["P03", "P01", "P02"]
    # This seed exercises both migrant copies in the last two actual requests.
    assert [e["parent"] for e in events] == ["P00", "P00", "P01", "P03", "P02"]
    replay = Search(MULTI, BASE, 8, "min")
    versions = {"P00": (BASE, 8)}
    for i, row in enumerate(events, 1):
        parent, island = replay.select(i)
        assert (parent, island) == (row["parent"], row["island"])
        context = json.loads(row["receipt"]["prompt"].splitlines()[-1])
        assert (context["source"], context["parent_score"]) == versions[parent]
        assert context["feedback"] == row["feedback"]
        assert replay.apply(i, row["source"], row["evaluation"]) == (
            row["best"],
            row["elites"],
        )
        versions[row["id"]] = row["source"], row["evaluation"]["score"]
    assert replay.last_migration_generation == 2
    assert any(p.metadata.get("migrant") for p in replay.programs.values())


@pytest.mark.parametrize(
    "changes, sources, reason",
    [
        ({"target": 8}, [], "target"),
        ({"target": 6}, [LOWER], "target"),
        ({"patience": 1}, [INVALID, TIE], "patience"),
        ({}, [LOWER, "quota"], "quota"),
        ({"iterations": 1}, [BASE, INVALID, LOWER], "iterations"),
    ],
)
def test_stop_at_confirmed_condition(search, changes, sources, reason):
    _, rows, stopped = search(*sources, strategy=MULTI | changes)
    assert stopped == reason
    if sources and sources[0] != LOWER:
        assert all("P01" not in row["elites"] for row in rows)


def test_stop_before_grant_and_timeout(search, monkeypatch):
    assert search(stop=lambda: True) == (BASE, [], "manual")
    times = iter([10, 12])
    monkeypatch.setattr(engine, "monotonic", lambda: next(times))
    assert search(strategy=MULTI | {"seconds": 1}) == (BASE, [], "time")


def test_call_limit_caps_attempts_and_prompt_uses_recent_feedback(search):
    winner, rows, reason = search(
        *[solve(str(i)) for i in range(10)],
        strategy=dict(
            MULTI, iterations=20, exploration=0, exploitation=0, weighted=100
        ),
        direction="max",
        limit=10,
    )
    assert winner == solve("9") and reason == "calls"
    assert [f["id"] for f in rows[-1]["feedback"]] == [
        f"P{i:02d}" for i in range(2, 10)
    ]
    context = json.loads(rows[-1]["receipt"]["prompt"].splitlines()[-1])
    assert context["feedback"] == rows[-1]["feedback"] and context["remaining"] == 1


def test_tied_incumbent_and_negative_scores_survive_full_capacity():
    config = dict(MULTI, bins=1, population=2, archive=2, migrationRate=0)
    db = Search(config, BASE, -10, "max")
    for i, value in enumerate([-5, -3, -3, -12, -11], 1):
        db.select(i)
        result = db.apply(i, solve(str(i)), {"valid": True, "score": value})
        assert len(db.programs) <= 2
    assert result == ("P02", ["P02", "P03"])
    assert db.last_migration_generation == 0
    assert all(len(grid) <= 1 for grid in db.island_feature_maps)


def test_migration_changes_local_exploration_without_duplicate_elites():
    config = dict(MULTI, migrationInterval=1, exploration=100, exploitation=0)
    search = Search(config, BASE, 8, "min")
    assert search.select(1) == ("P00", 1)
    assert search.apply(1, LOWER, {"valid": True, "score": 6}) == (
        "P01",
        ["P01", "P00"],
    )
    assert search.select(2) == ("P01", 2)
    assert search.parent.metadata["migrant"] is True
