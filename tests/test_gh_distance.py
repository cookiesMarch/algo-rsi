"""Total-distance registration and reuse of already saved PyVRP evidence."""

import json

import pytest

from algo_rsi.projects import (
    gh_alns,
    gh_b,
    gh_distance,
    gh_native,
    gh_study,
    scope,
    search,
)


@pytest.mark.parametrize("study", [gh_distance.B, gh_distance.C], ids=["pyvrp", "alns"])
def test_distance_budget_requires_exact_registration(study):
    files = scope.directory(gh_distance.EXAMPLES / study.name)
    cfg = scope.manifest(files)
    strategy = json.loads(files["strategy.json"])["strategy"]
    assert cfg["direction"] == "min"
    assert gh_study.registered(files, cfg) is study
    assert gh_study.call_cap(files, cfg, study) == 2000
    modified = files | {"README.md": "modified registration"}
    assert gh_study.registered(modified, cfg) is None
    with pytest.raises(ValueError, match="1–1000"):
        search.prepare(modified, cfg, strategy, 2000)
    with pytest.raises(ValueError, match="1–2000"):
        search.prepare(files, cfg, strategy, 2001)
    with pytest.raises(ValueError, match="600"):
        search.prepare(files, cfg, strategy | {"iterations": 601}, 2000)
    if study.alns:
        assert gh_alns._frozen_sources(True)["judge.py"] == files["judge.py"]


def test_distance_pyvrp_revalidates_original_without_running_a_solver(monkeypatch):
    files = scope.directory(gh_distance.EXAMPLES / gh_distance.B.name)
    cfg = scope.manifest(files)
    strategy = json.loads(files["strategy.json"])["strategy"]
    monkeypatch.setattr(gh_native, "check_environment", lambda: None)

    def no_solve(*args, **kwargs):
        pytest.fail("saved official baseline must not call the solver")

    monkeypatch.setattr(gh_native, "solve", no_solve)
    legacy_files = scope.directory(gh_b.ROOT)
    legacy = gh_b.baseline(legacy_files, scope.manifest(legacy_files))
    plan = search.prepare(files, cfg, strategy, 2000)
    baseline = plan["baseline"]
    assert baseline["direction"] == "min" and baseline["baselineSource"] == "official5s"
    assert baseline["score"] == legacy["metrics"]["distance"]
    assert baseline["score"] > 0 and legacy["score"] == 0
    assert baseline["artifacts"]["instances"] == legacy["artifacts"]["instances"]
    assert baseline["artifacts"]["comparison"]["meanGainPct"] == 0
    assert "Minimize the sum" in plan["proposalContext"]["protocol"]
    assert search.prepare(files, cfg, strategy, 2000, replay_record=plan) == plan


def test_total_distance_and_mean_gain_can_disagree():
    def rows(values):
        return [
            {
                "name": str(index),
                "valid": True,
                "distance": distance,
                "vehicles": 1,
                "observation": {"seed": 42},
            }
            for index, distance in enumerate(values, 1)
        ]

    judge = gh_distance.B.judge
    base = gh_b._result(
        rows([20, 200, 100, 100, 100, 100]), 0, judge=judge, direction="min"
    )
    higher = gh_b._result(
        rows([10, 219, 100, 100, 100, 100]), 0, base, judge=judge, direction="min"
    )
    lower = gh_b._result(
        rows([30, 181, 100, 100, 100, 100]), 0, base, judge=judge, direction="min"
    )
    assert lower["score"] < base["score"] < higher["score"]
    assert higher["artifacts"]["comparison"]["meanGainPct"] > 0
    assert lower["artifacts"]["comparison"]["meanGainPct"] < 0
    assert lower["artifacts"]["comparison"]["retain"]
    assert not higher["artifacts"]["comparison"]["retain"]
