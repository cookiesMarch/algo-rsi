"""Exercise the optional deterministic policy with independent sample populations."""

import pytest

from algo_rsi.custom.islands import Search
from algo_rsi.custom.strategy import PRESETS, validate


@pytest.mark.parametrize(
    "direction,baseline,scores,features",
    [
        ("max", 0, [1, 99, 2, 3, 2, 3, 3, 3], None),
        (
            "min",
            100,
            [98, 1, 95, 92, 94, 92, 92, 92],
            {"early_progress": 0.3, "repair_load": 0.2},
        ),
    ],
    ids=("ordinary-max", "full-algorithm-min"),
)
def test_new_best_followup_replays_with_cooldown(direction, baseline, scores, features):
    strategy = PRESETS["standard"] | {"migrationRate": 0}
    baseline_code = "baseline"
    searches = [
        Search(
            strategy | {"followNewBest": True},
            baseline_code,
            baseline,
            direction,
            features=features,
        )
        for _ in range(2)
    ]
    control = Search(strategy, baseline_code, baseline, direction, features=features)
    selections = []
    for i, score in enumerate(scores, 1):
        runtime = []
        for db in [*searches, control]:
            parent, island = db.select(i)
            details = db.lineage()
            # OpenEvolve submits separately after the application prepares the grant.
            submitted, inspirations = db.sample_from_island(island - 1, 4)
            assert submitted.id.split(":")[0] == parent
            if db in searches and features and i == 2:
                assert {item.id for item in inspirations} == {"P00"}
            assert island == (i - 1) % strategy["islands"] + 1
            assert db.select(i) == (parent, island)
            best, archive = db.apply(
                i, f"candidate {i}", {"valid": i != 2, "score": score}, features=features
            )
            assert "P02" not in archive and "P02" not in db.programs
            runtime.append((parent, details, best, archive))
        assert runtime[0] == runtime[1]
        assert runtime[0][2:] == runtime[2][2:]
        assert "parentSelection" not in runtime[2][1]
        if runtime[0][1].get("parentSelection"):
            selections.append((i, runtime[0][0]))
            assert runtime[0][1]["migrant"] is False
        if i == 2:
            assert runtime[0][1]["fromIsland"] == 1
            assert runtime[2][0] == "P00"
    assert selections == [(2, "P01"), (5, "P04")]


def test_followup_flag_is_optional_and_projects_only():
    base = PRESETS["quick"]
    assert validate(base) == base
    for value in [False, True]:
        strategy = base | {"followNewBest": value}
        assert validate(strategy, allow_followup=True) == strategy
        with pytest.raises(ValueError, match="进化策略"):
            validate(strategy)
    for value in [0, 1, None, "true"]:
        with pytest.raises(ValueError, match="进化策略"):
            validate(base | {"followNewBest": value}, allow_followup=True)
