from copy import deepcopy

import pytest

from algo_rsi.custom.strategy import PRESETS, stop_reason, validate


@pytest.mark.parametrize("strategy", list(PRESETS.values()))
def test_presets_have_no_authority(strategy):
    assert validate(deepcopy(strategy)) == strategy
    assert "limit" not in strategy


@pytest.mark.parametrize(
    ("key", "bad"),
    [
        ("patience", True),
        ("iterations", 1001),
        ("target", float("inf")),
        ("target", 2**56),
        ("target", True),
        ("seconds", -1),
        ("islands", 0),
        ("population", 1),
        ("archive", 11),
        ("bins", 0),
        ("exploration", 80),
        ("exploitation", -1),
        ("weighted", 0.5),
        ("migrationInterval", 0),
        ("migrationRate", 101),
        ("seed", -1),
        ("unknown", 1),
    ],
)
def test_strategy_rejects_bad_values(key, bad):
    with pytest.raises(ValueError):
        validate({**PRESETS["quick"], key: bad})


def test_stop_conditions_respect_direction_and_distinct_counters():
    params = {
        "limit": 8,
        "attempts": 5,
        "valid": 3,
        "stale": 2,
        "best": 4,
        "direction": "min",
        "elapsed": 12.5,
    }
    s = {**PRESETS["quick"], "iterations": 4, "target": 2, "patience": 3}
    assert stop_reason(s, **params) is None
    for key, value, reason in [
        ("best", 2, "target"),
        ("valid", 4, "iterations"),
        ("attempts", 8, "calls"),
        ("stale", 3, "patience"),
        ("direction", "max", "target"),
    ]:
        assert stop_reason(s, **{**params, key: value}) == reason
    assert stop_reason({**s, "seconds": 12}, **params) == "time"
    assert stop_reason({**s, "target": 0, "patience": 0}, **params) is None
