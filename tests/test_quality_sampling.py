import pytest
from openevolve.database import Program

from algo_rsi.custom import quality
from algo_rsi.custom.islands import Search
from algo_rsi.custom.quality import _shape
from algo_rsi.custom.strategy import PRESETS, validate
from algo_rsi.projects.worker import pack


@pytest.mark.parametrize("extra", [{"qualitySearch": True}, {"qualitySearch": False}])
def test_quality_flag_is_optional_and_projects_only(extra):
    base = PRESETS["quick"]
    for followup in ({}, {"followNewBest": True}):
        configured = base | followup | extra
        assert validate(configured, allow_followup=True) == configured
        with pytest.raises(ValueError, match="进化策略"):
            validate(configured)
    for value in (None, 0, 1, "true"):
        with pytest.raises(ValueError, match="布尔值"):
            validate(base | {"qualitySearch": value}, allow_followup=True)


@pytest.mark.parametrize("direction,sign", [("min", -1), ("max", 1)])
@pytest.mark.parametrize("features", [None, {"earlyGain": 0.5, "lastImprovement": 0.7}])
def test_quality_sampling_replays_once_per_attempt(direction, sign, features):
    strategy = PRESETS["standard"] | {
        "qualitySearch": True,
        "migrationInterval": 1,
        "exploration": 0,
        "exploitation": 100,
        "weighted": 0,
    }
    mechanisms = [
        "return values[0]",
        "return sum(values)",
        "return max(values)",
        "return sum(v for v in values if v > 0)",
        "return min(values)",
        "return sorted(values)[0]",
        "return sum(values) / len(values)",
        "return sorted(values)[-1]",
    ]

    def run(quality):
        db = Search(
            strategy | {"qualitySearch": quality},
            pack({"target": "return 0"}),
            0,
            direction,
            features=features,
        )
        trail = []
        for attempt, code in enumerate(mechanisms, 1):
            label, island = db.select(attempt)
            lineage = db.lineage()
            parent, refs = db.sample_from_island(island - 1, num_inspirations=4)
            assert parent.id.split(":")[0] == label
            assert db.select(attempt) == (label, island)
            assert db.lineage() == lineage
            assert db.sample_from_island(island - 1, num_inspirations=4) == (
                parent,
                refs,
            )
            assert refs == ([item for _, item in db.references] if features else [])
            assert (
                len({parent.code, *(p.code for _, p in db.references)})
                == len(db.references) + 1
            )
            assert len(db.references) <= 4
            assert all(p.metrics["valid"] for _, p in db.references)
            assert "P03" not in db.programs
            best, archive = db.apply(
                attempt,
                pack({"target": code}),
                {"valid": attempt != 3, "score": (10 if attempt == 1 else 1) * sign},
                features=features,
            )
            assert best == archive[0] == "P01"
            trail.append((label, lineage, [(role, p.id) for role, p in db.references]))
        assert db.last_migration_generation > 0
        assert any(p.metadata.get("migrant") for p in db.programs.values())
        return trail

    first = run(True)
    assert first == run(True)
    assert first[1][0] == "P01"
    assert first[1][1]["parentSelection"] == "newBestFollowup"
    assert first[4][0] != "P01"
    assert first[4][1]["parentSelection"] == "stagnationNovelty"
    assert first[4][1]["selectionEvidence"]["attemptsSinceBest"] == 3
    assert any(role == "crossIsland" for _, _, refs in first for role, _ in refs)
    assert all("selectionEvidence" not in item[1] for item in run(False))


def test_small_archives_remain_usable_when_every_slot_protects_an_elite():
    strategy = PRESETS["quick"] | {
        "qualitySearch": True,
        "islands": 2,
        "population": 2,
        "archive": 2,
        "migrationInterval": 1,
    }
    db = Search(strategy, "return 0", 0, "max")
    for attempt in range(1, 12):
        label, _ = db.select(attempt)
        assert label in db.archive
        best, elites = db.apply(
            attempt, f"return {attempt}", {"valid": attempt % 3 == 0, "score": attempt}
        )
        assert best == elites[0]
        assert len(db.programs) <= 2
        assert len(elites) == (1 if attempt < 3 else 2)
        if attempt == 2:
            assert db.lineage()["selectionEvidence"]["parentUses"] == 1


def test_migrant_shares_original_attempt_count_without_duplicate_reference():
    strategy = PRESETS["quick"] | {
        "qualitySearch": True,
        "islands": 2,
        "migrationInterval": 1,
        "exploration": 100,
        "exploitation": 0,
        "weighted": 0,
    }
    db = Search(strategy, "return 0", 0, "max")
    assert db.select(1) == ("P00", 1)
    db.apply(1, "return -1", {"valid": True, "score": -1})
    assert db.select(2) == ("P00", 2)
    assert db.parent.id == "P00:1"
    assert db.lineage()["migrant"]
    assert db.lineage()["selectionEvidence"]["parentUses"] == 1
    assert [p.id for _, p in db.references] == ["P01"]


def test_structural_novelty_ignores_literal_changes_but_detects_control_flow():
    first = pack({"target": "    return 1 + x\n"})
    literal = pack({"target": "    return 2 + x\n"})
    mechanism = pack({"target": "    return x if x >= 0 else -x\n"})
    assert _shape(first) == _shape(literal)
    assert _shape(first) != _shape(mechanism)


def test_large_population_profiles_are_reused_within_its_own_search(monkeypatch):
    tracked = []

    def shape(code):
        tracked.append(code)
        return _shape(code)

    monkeypatch.setattr(quality, "_shape", shape)
    strategy = PRESETS["quick"] | {"qualitySearch": True, "population": 150}
    db = Search(strategy, "return 0", 0, "min")
    for attempt in range(1, 140):
        db.add(
            Program(
                id="pending",
                code=f"return {attempt}",
                metrics={"valid": 1, "combined_score": -attempt},
            ),
            attempt,
            0,
        )
    db.select(140)
    assert len(db.quality.shapes) == len(db.programs) == 140
    assert len(set(tracked)) == len(tracked) == 140
    db.select(141)
    assert len(tracked) == 140

    separate = Search(strategy, "return 0", 0, "min")
    separate.select(1)
    assert separate.quality.shapes == separate.quality.distances == {}
    assert len(separate.quality.sources) == 1


def test_profiles_drop_evicted_programs_but_usage_retains_only_digests():
    strategy = PRESETS["quick"] | {"qualitySearch": True, "population": 2, "archive": 1}
    db = Search(strategy, "return 0", 0, "max")
    db.select(1)
    db.apply(1, "return 1", {"valid": True, "score": 1})
    db.select(2)
    original = db.quality.sources["P01"]
    assert original in db.quality.shapes and db.quality.uses[original] == 1
    db.apply(2, "return 2", {"valid": True, "score": 2})
    db.select(3)
    assert "P01" not in db.programs
    assert (
        original not in db.quality.shapes
        and original not in db.quality.sources.values()
    )
    assert db.quality.uses[original] == 1
    assert all(len(key) == 32 and isinstance(key, bytes) for key in db.quality.uses)
