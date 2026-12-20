"""Search mode schema and deterministic budget advice for fair comparisons."""

import json

import pytest
from test_budget_views import render

from algo_rsi.custom.strategy import PRESETS, recommend_budget, validate


@pytest.mark.parametrize("mode", ["native", "adaptive"])
def test_opt_in_modes_require_project_quality_search(mode):
    strategy = PRESETS["standard"] | {"qualitySearch": True, "searchMode": mode}
    assert validate(strategy, allow_followup=True) == strategy
    with pytest.raises(ValueError, match="检查进化策略"):
        validate(strategy)
    for extra in ({"qualitySearch": False}, {"followNewBest": True}):
        with pytest.raises(ValueError, match="须启用质量搜索"):
            validate(strategy | extra, allow_followup=True)


@pytest.mark.parametrize("mode", [None, True, "quality", "unknown", [], {}])
def test_invalid_modes_are_rejected(mode):
    strategy = PRESETS["standard"] | {"qualitySearch": True, "searchMode": mode}
    with pytest.raises(ValueError, match="搜索方式"):
        validate(strategy, allow_followup=True)


def test_budget_advice_preserves_stopping_and_matches_browser():
    strategy = PRESETS["deep"] | {
        "iterations": 40,
        "seconds": 900,
        "target": 15,
        "migrationInterval": 10,
    }
    expected = {
        "islands": 5,
        "population": 41,
        "archive": 10,
        "migrationInterval": 4,
        "migrationRate": 10,
    }
    cases = [(25, strategy), (60, strategy), (2000, strategy), (2, strategy)]
    payload = []
    for limit, config in cases:
        for mode in ({}, {"searchMode": "native"}, {"searchMode": "adaptive"}):
            original = config | {"qualitySearch": True} | mode
            advice = recommend_budget(original, limit=limit)
            assert set(advice) == set(expected)
            assert validate(original | advice, allow_followup=True)
            assert recommend_budget(original | advice, limit=limit) == advice
            assert advice == recommend_budget(config, limit=limit)
            payload.append((original, limit, advice))
    assert recommend_budget(strategy, limit=60) == expected
    assert recommend_budget(strategy, limit=2) == expected | {
        "islands": 1,
        "population": 3,
        "archive": 1,
        "migrationInterval": 10,
        "migrationRate": 0,
    }
    render(
        "const {recommendBudget}=await import('./web/strategy.js')\n"
        f"for (const [strategy, limit, expected] of {json.dumps(payload)}) "
        "assert.deepEqual(recommendBudget(strategy,limit),expected)\n"
    )
