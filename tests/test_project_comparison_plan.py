"""Matched native preflight is a local capability and checks historical evidence."""

from copy import deepcopy
from uuid import uuid4

import pytest

from algo_rsi.agent import routing
from algo_rsi.experiment.records import digest, save
from algo_rsi.projects import gh_distance, search
from algo_rsi.server import Problem, Workspace


@pytest.fixture
def comparison(tmp_path, monkeypatch):
    root = gh_distance.EXAMPLES / gh_distance.B.name
    app = Workspace(tmp_path / "repo", tmp_path / "data", None, roots=(root,))
    meta = app.write("/api/projects/inspect", {"id": "local-1"})
    strategy = meta["nativeSearch"]["strategy"] | {"iterations": 5, "seconds": 60}
    body = {
        "config": meta["config"],
        "snapshot": meta["snapshot"],
        "trusted": True,
        "strategy": strategy | {"qualitySearch": True, "searchMode": "native"},
        "approvedDependencies": meta["intake"]["environment"]["dependencies"],
        "limit": 5,
    }
    baseline = deepcopy(gh_distance.B.official)
    checked = []
    monkeypatch.setenv(routing.ENV, routing.DEFAULT)
    monkeypatch.setattr(search, "check_environment", checked.append)

    def no_solve(*args, **kwargs):
        pytest.fail("preparing a matched comparison must use the saved receipt")

    monkeypatch.setattr(type(gh_distance.B), "baseline", no_solve)
    return app, body, baseline, checked


def test_replays_same_baseline_and_freezes_seed_in_normal_pending_ticket(comparison):
    app, body, baseline, checked = comparison
    approvals = []
    for mode in ("native", None, "adaptive"):
        strategy = dict(body["strategy"])
        if mode is None:
            strategy.pop("searchMode")
        else:
            strategy["searchMode"] = mode
        request = body | {"strategy": strategy}
        plan = app.projects.comparison_plan(request, baseline=baseline, model_seed=42)
        ticket, files, frozen = app.projects.pending
        assert ticket == plan["ticket"]
        assert frozen["strategy"] == strategy
        assert frozen["qualityContext"]["version"] == (5 if mode == "adaptive" else 1)
        assert frozen["baseline"] == baseline
        assert frozen["snapshot"] == digest(files) == request["snapshot"]
        assert frozen["modelPolicy"] == {
            "version": 1,
            "seed": 42,
            "weights": {"gpt-6.1-terra": 90, "gpt-6.2-sol": 10},
        }
        assert plan["token"] == frozen["token"]
        assert plan["selftestGate"]["blocked"] is False
        approvals.append(plan["token"])
    assert len(set(approvals)) == 3
    assert checked == [gh_distance.B] * 3
    with pytest.raises(Problem, match="再次确认调用上限"):
        app.write(
            "/api/projects/start",
            {"ticket": ticket, "confirm": frozen["token"], "consent": True},
        )
    baseline["metrics"]["vehicles"] = -1
    assert frozen["baseline"]["metrics"]["vehicles"] != -1


def test_match_fields_cannot_arrive_from_http(comparison):
    app, body, baseline, _ = comparison
    with pytest.raises(Problem, match="核对项目操作"):
        app.write("/api/projects/comparison_plan", body)
    for extra in ({"baseline": baseline}, {"model_seed": 42}, {"replay_record": {}}):
        with pytest.raises(Problem, match="请先检查"):
            app.write("/api/projects/plan", body | extra)
        assert app.projects.pending is None


def test_tampering_or_missing_registered_origin_rejected(comparison):
    app, body, baseline, checked = comparison
    for invalid in ({"baseline": baseline}, baseline | {"score": baseline["score"] + 1}):
        with pytest.raises(Problem, match="原版基线回执不符"):
            app.projects.comparison_plan(body, baseline=invalid, model_seed=42)
    for invalid_seed in (-1, True, 2**32):
        with pytest.raises(Problem, match="提案模型配置无效"):
            app.projects.comparison_plan(body, baseline=baseline, model_seed=invalid_seed)
    assert checked == [gh_distance.B] * 2
    meta = app.write("/api/projects/inspect", {"id": "vrptw"})
    request = body | {
        "config": meta["config"],
        "snapshot": meta["snapshot"],
        "approvedDependencies": meta["intake"]["environment"]["dependencies"],
    }
    with pytest.raises(Problem, match="仅支持有基线回执的登记项目"):
        app.projects.comparison_plan(request, baseline=baseline, model_seed=42)
    assert app.projects.pending is None


def test_existing_failed_selftest_and_local_lock_block_approval(comparison):
    app, body, baseline, _ = comparison
    gate = app.projects.selftests
    config = body["config"]
    files = app.projects.snapshot[1]
    binding = gate.binding(body["snapshot"], config)
    with gate.locked(files, config, dedicated=True) as receipt:
        save(
            receipt,
            {
                "binding": binding,
                "revision": uuid4().hex,
                "examples": digest([]),
                "status": "failed",
            },
        )
    with pytest.raises(Problem, match="自测结果与预期不符") as error:
        app.projects.comparison_plan(body, baseline=baseline, model_seed=42)
    assert error.value.status == 409
    assert app.projects.pending is None
    with app.projects.local:
        with pytest.raises(Problem, match="本地评测尚未完成") as error:
            app.projects.comparison_plan(body, baseline=baseline, model_seed=42)
        assert error.value.status == 409


def test_match_only_routing_still_measures_a_fresh_baseline(comparison):
    app, body, _, _ = comparison
    meta = app.write("/api/projects/inspect", {"id": "vrptw"})
    request = body | {
        "config": meta["config"],
        "snapshot": meta["snapshot"],
        "approvedDependencies": meta["intake"]["environment"]["dependencies"],
    }
    plan = app.projects.comparison_plan(request, baseline=None, model_seed=123)
    ticket, _, frozen = app.projects.pending
    assert ticket == plan["ticket"] and frozen["modelPolicy"]["seed"] == 123
    assert frozen["baseline"]["valid"] and frozen["baseline"]["score"] == 158
