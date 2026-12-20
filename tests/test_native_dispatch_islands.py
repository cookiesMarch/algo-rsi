"""Exercise the native selector and migration hooks with offline model turns."""

import sys

import pytest
from test_project_search import app, inspect_and_plan  # noqa: F401

from algo_rsi.custom.continuous import ContinuousSearch
from algo_rsi.custom.strategy import PRESETS
from algo_rsi.projects import continuous_control, history, search


def test_migration_due_uses_accepted_generations_and_respects_disabled_rate():
    options = PRESETS["standard"] | {
        "islands": 5,
        "migrationInterval": 4,
        "migrationRate": 10,
        "exploration": 0,
        "exploitation": 100,
    }
    db = ContinuousSearch(
        options, "initial", 0, "max", asynchronous=True, dispatch=True
    )
    no_migration = ContinuousSearch(
        options | {"migrationRate": 0}, "initial", 0, "max", dispatch=True
    )
    try:
        pending = [0] * 5
        for attempt in range(1, 7):
            island = db.choose_island(attempt, tuple(pending))
            db.sample_from_island(island)
            db.select(attempt)
            pending[island] += 1
            if attempt <= 5:
                pending[island] -= 1
            score = attempt if attempt <= 2 else 1
            db.apply(attempt, f"program-{attempt}", {"valid": True, "score": score})
            db.committed(attempt)
            if attempt == 1:
                assert db.last_migration_attempt == 0
            if attempt >= 2:
                assert db.last_migration_attempt == 2
        assert db.best_program_id == "P02"
        db.island_generations[0] = db.last_migration_generation + 4
        assert db.should_migrate()
        no_migration.island_generations[0] = 100
        assert not no_migration.should_migrate()
        assert no_migration.population_strategy.migration_due is None
    finally:
        db.close()
        no_migration.close()


@pytest.mark.skipif(sys.platform != "darwin", reason="macOS project runner required")
def test_native_multi_island_prefetch_rebuilds_from_actual_commit_order(
    app,  # noqa: F811
    tmp_path,
    monkeypatch,
):
    monkeypatch.setenv("ALGO_RSI_CANDIDATE_WORKERS", "2")
    fake = tmp_path / "fake"
    ready = tmp_path / "p02-consumed"
    consume = continuous_control.NativeJournal.consume

    def consume_then_release(journal, attempt, result):
        consume(journal, attempt, result)
        if attempt == 2:
            ready.touch()

    monkeypatch.setattr(
        continuous_control.NativeJournal, "consume", consume_then_release
    )
    gate = """
import time
if i == 1:
    deadline = time.monotonic() + 10
    ready = pathlib.Path(__file__).with_name("p02-consumed")
    while not ready.exists() and time.monotonic() < deadline:
        time.sleep(.01)
if i == -1:"""
    fake.write_text(
        fake.read_text().replace("if i==1:", gate).replace("if i==3:", "if i==-1:")
    )
    strategy = PRESETS["standard"] | {
        "qualitySearch": True,
        "searchMode": "adaptive",
        "islands": 5,
        "iterations": 9,
        "migrationInterval": 2,
        "migrationRate": 10,
        "exploration": 0,
        "exploitation": 100,
        "weighted": 0,
    }
    request = inspect_and_plan(app, limit=9, strategy=strategy)
    run = app.write("/api/projects/start", request | {"confirmLimit": 9})
    app.projects.worker.join(timeout=35)
    folder = app.projects.folder(run["id"])
    record = history.load(folder)
    assert record["status"] == "completed"
    assert record["dispatchPolicy"] == 1
    rows = record["events"]
    assert len(rows) == 9
    assert [row["island"] for row in rows[:5]] == [1, 2, 3, 4, 5]
    assert rows[1]["commitOrder"] < rows[0]["commitOrder"]
    assert rows[5]["selectionEvidence"]["sampledAfter"] == 1
    assert rows[5]["selectionEvidence"]["islandPlacement"] == {
        "pending": [1, 0, 1, 1, 1],
        "reason": "newBest",
    }
    assert rows[5]["island"] in {1, 3}
    assert rows[5]["island"] != rows[1]["island"]
    assert "P02" in {rows[5]["parent"], *rows[5]["referenceIds"]}
    assert rows[6]["island"] == rows[1]["island"]
    assert rows[6]["selectionEvidence"]["islandPlacement"]["reason"] == "rebalance"
    assert any(
        row["selectionEvidence"]["retainedMigrationsAfterPreviousAttempt"]
        for row in rows
    )
    assert search.verify(folder) == {"verified": True}
    rows[5]["selectionEvidence"]["islandPlacement"]["pending"][0] = 0
    history.store(folder, record)
    with pytest.raises(ValueError):
        search.verify(folder)
