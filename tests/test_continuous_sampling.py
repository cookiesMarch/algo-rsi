from copy import deepcopy
from random import getstate
from sys import float_info

import pytest
from openevolve.database import Program

from algo_rsi.custom.continuous import ContinuousSearch, _sampling_weights
from algo_rsi.custom.strategy import PRESETS


def _search(
    mode="adaptive",
    *,
    score=0,
    direction="max",
    asynchronous=False,
    exchange=False,
    **settings,
):
    return ContinuousSearch(
        PRESETS["standard"]
        | {
            "islands": 2,
            "archive": 1,
            "population": 6,
            "qualitySearch": True,
            "searchMode": mode,
            "exploration": 0,
            "exploitation": 100,
            "migrationInterval": 1,
        }
        | settings,
        "def solve(x): return x",
        score,
        direction,
        asynchronous=asynchronous,
        exchange=exchange,
    )


def _record(db, attempt, after, submitted):
    parent, refs = submitted
    assert db.select(attempt) == (parent.id.split(":")[0], db.island_for(attempt) + 1)
    assert db.parent == parent
    assert db.references == [("native", reference) for reference in refs]
    lineage = db.lineage()
    evidence = lineage["selectionEvidence"]
    assert lineage["parentSelection"] == "native"
    assert evidence["policy"] == "openevolve-0.4.1-continuous"
    assert evidence["parentCopy"] == parent.id
    assert evidence["sampledAfter"] == after
    assert evidence["sampledIds"] == [p.id for p in refs]
    assert db.select(attempt) == (parent.id.split(":")[0], db.island_for(attempt) + 1)
    assert db.lineage() == lineage
    assert len(refs) <= 4
    assert len({p.code for p in refs} | {parent.code}) == len(refs) + 1
    assert all(p.metrics["valid"] for p in [parent, *refs])
    return lineage


def _trace(mode):
    db = _search(mode, exploration=100, exploitation=0)
    try:
        # Empty current island forces the stock fallback path. It must never
        # allocate a new UUID parent, even under exploration.
        db.set_current_island(1)
        rng = getstate()
        feature_stats = deepcopy(db.feature_stats)
        first, second = db.sample_from_island(0), db.sample_from_island(1)
        assert db.feature_stats == feature_stats
        assert db.attempt == 0 and db.parent is None and db.references == []
        assert list(db.programs) == ["P00"]
        assert first[0].id == second[0].id == "P00"
        first_entry = _record(db, 1, 0, first)
        db.apply(1, "def solve(x): return x + 1", {"valid": True, "score": 1})
        third = db.sample_from_island(0, 8)
        assert db.attempt == 1 and db.parent == first[0]
        assert {p.id for p in [third[0], *third[1]]} == {"P00", "P01"}
        second_entry = _record(db, 2, 0, second)
        assert second_entry["selectionEvidence"][
            "retainedMigrationsAfterPreviousAttempt"
        ] == ["P01:1"]
        db.apply(2, "def solve(x): return x - 1", {"valid": False, "score": 100})
        fourth = db.sample_from_island(1)
        assert fourth[0].id == "P01:1"
        third_entry = _record(db, 3, 1, third)
        db.apply(3, "def solve(x): return x + 2", {"valid": True, "score": 2})
        fourth_entry = _record(db, 4, 2, fourth)
        assert fourth_entry["migrant"] and fourth_entry["fromIsland"] == 1
        assert not any(key.startswith("P02") for key in db.programs)
        assert getstate() == rng
        return first_entry, second_entry, third_entry, fourth_entry
    finally:
        db.close()


def test_queued_samples_and_migrations_replay_with_native_sampling():
    assert _trace("adaptive") == _trace("native")


def test_empty_island_exploration_uses_known_program_and_preserves_live_state():
    db = _search(exploration=100, exploitation=0)
    try:
        db.set_current_island(1)
        with pytest.raises(ValueError, match="out_of_order_island"):
            db.sample_from_island(1)
        first = db.sample_from_island(0)
        with pytest.raises(ValueError, match="missing_selection"):
            db.select(2)
        second = db.sample_from_island(1, 0)
        assert first[0].id == second[0].id == "P00"
        assert second[1] == []
        assert db.current_island == 1
        assert db.islands == [{"P00"}, set()]
        assert db.select(1) == ("P00", 1)
        assert db.select(2) == ("P00", 2)
    finally:
        db.close()
    db.close()


@pytest.mark.parametrize(
    ("scores", "expected"),
    [
        ((-float_info.max, -float_info.min, -float_info.min, 0), (1, 1.5, 1.5, 2)),
        ((-1e-320, 0, 1e-320), (1, 1.5, 2)),
        ((1e-320, 2e-320), (1, 2)),
        ((float_info.max / 2, float_info.max), (1, 2)),
        ((1.0, 4.0), (1, 4)),
    ],
)
def test_weight_projection_preserves_order_ties_and_original_map_features(
    scores, expected
):
    programs = {
        str(i): Program(id=str(i), code=str(i), metrics={"combined_score": score})
        for i, score in enumerate(scores)
    }
    view, transformed = _sampling_weights(programs, ["complexity", "score"])
    assert tuple(p.metrics["combined_score"] for p in view.values()) == expected
    assert tuple(p.metrics["combined_score"] for p in programs.values()) == scores
    if transformed:
        assert tuple(p.metrics["score"] for p in view.values()) == scores
        assert all("score" not in p.metrics for p in programs.values())
    else:
        assert view is programs


def test_weighted_sampling_records_projection_with_unmodified_returned_scores():
    db = _search(
        score=2,
        direction="min",
        islands=1,
        exploration=0,
        exploitation=0,
        weighted=100,
    )
    try:
        db.sample_from_island(0)
        db.select(1)
        db.apply(1, "def solve(x): return x + 1", {"valid": True, "score": 1})
        original_stats = deepcopy(db.feature_stats)
        parent, refs = db.sample_from_island(0)
        assert {p.metrics["combined_score"] for p in [parent, *refs]} == {-2, -1}
        assert db.feature_stats == original_stats
        db.select(2)
        assert db.selection() == ("P01", ["P01"])
        assert db.lineage()["selectionEvidence"]["weightTransform"] == "positive-rank"
    finally:
        db.close()


@pytest.mark.parametrize("exchange", [False, True])
def test_exchange_uses_only_the_population_visible_when_sampled(exchange):
    db = _search(
        asynchronous=True,
        exchange=exchange,
        migrationRate=0,
        exploration=100,
        exploitation=0,
    )
    try:
        first = db.sample_from_island(0)
        second = db.sample_from_island(1)
        db.select(2)
        db.apply(2, "def solve(x): return x + 2", {"valid": True, "score": 2})
        db.committed(2)
        third = db.sample_from_island(0, 1)
        assert third[0] == first[0]
        assert [p.id for p in third[1]] == (["P02"] if exchange else [])
        db.select(1)
        db.apply(1, "def solve(x): return x - 1", {"valid": False, "score": 100})
        db.committed(1)
        db.select(3)
        evidence = db.lineage()["selectionEvidence"]
        assert evidence["sampledAfter"] == 1
        assert evidence["sampledIds"] == (["P02"] if exchange else [])
        if exchange:
            assert evidence["exchangeReference"] == "P02"
            assert evidence["branch"] == "P03"
        else:
            assert "exchangeReference" not in evidence
        assert first[1] == second[1] == []
        assert "P01" not in db.programs
        assert db.sample_from_island(0, 0)[1] == []
    finally:
        db.close()


def test_exchange_skips_migrant_ancestry_across_an_evicted_parent():
    db = _search(exchange=True, archive=5, exploration=100, exploitation=0)
    try:
        for attempt, (source, parent, score) in enumerate(
            [
                ("return x + 1", "P00", 9),
                ("return x * 2", "P01", 5),
                ("return x * x + 3", "P02", 10),
                ("return abs(x) or 4", "P00", 2),
            ],
            1,
        ):
            db.add(
                Program(
                    id="candidate",
                    code=f"def solve(x): {source}",
                    parent_id=parent,
                    metrics={"valid": True, "combined_score": score},
                ),
                attempt,
                0,
            )
        # Only the copy of P03 lives on the sampled island. Its P01 ancestor
        # remains in the ranked archive, but intermediate P02 has been evicted.
        db._migrate_one("P03", 1)
        db.archive.discard("P02")
        db.islands[0].discard("P02")
        db.island_feature_maps[0] = {
            cell: key for cell, key in db.island_feature_maps[0].items() if key != "P02"
        }
        db._remove_program_if_orphaned("P02")
        assert "P02" not in db.programs
        db.sample_from_island(0)
        parent, refs = db.sample_from_island(1, 1)
        assert parent.id == "P03:1"
        assert [program.id for program in refs] == ["P04"]
        db.select(1)
        db.select(2)
        assert db.lineage()["selectionEvidence"]["exchangeReference"] == "P04"
        assert db.lineage()["selectionEvidence"]["branch"] == "P01"
    finally:
        db.close()


def test_exchange_leaves_a_better_descendant_to_native_sampling():
    from algo_rsi.custom.continuous import _exchange_reference

    db = _search(exchange=True, archive=5)
    try:
        for i, parent in enumerate(("P00", "P01", "P00"), 1):
            db.add(
                Program(
                    id="child",
                    code=f"def solve(x): return x + {i}",
                    parent_id=parent,
                    metrics={"valid": True, "combined_score": 10 if i == 2 else i},
                ),
                i,
                0,
            )
        assert db.best_program_id == "P02"
        other = _exchange_reference(db, db.programs["P01"], 0, db._branches)
        assert other.id == "P03"
    finally:
        db.close()
