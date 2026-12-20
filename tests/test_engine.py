import json

import pytest
from test_delivery import git

from algo_rsi.delivery import Trials
from algo_rsi.engine import search
from algo_rsi.rules import BASELINE_RULE
from tools.engine_check import WINNER, FixedAgent
from vrptw.adapter import DEV_SEEDS

pytest_plugins = ("test_delivery",)


def test_step_grant_updates_parent_and_preserves_latest_evaluation_after_failure(repo):
    trials = Trials(repo, git(repo, "rev-parse", "HEAD"))
    baseline = trials.evaluate(trials.base, BASELINE_RULE, DEV_SEEDS)
    events = []
    best = search(
        trials=trials,
        agent=FixedAgent(),
        baseline=baseline,
        emit=events.append,
        suggestion=lambda: "关注需求量。" if len(events) == 4 else "",
    )
    assert [e["phase"] for e in events] == ["started", "finished"] * 3
    win, failed, loss = events[1::2]
    assert win["verdict"] == "promoted"
    assert best == failed["parent"] == loss["parent"] == win["trial"]["sha"]
    assert failed["verdict"] == "invalid_response" and failed["trial"] is None
    assert loss["verdict"] == "rejected"
    prompt = json.loads(loss["receipt"]["prompt"].splitlines()[-1])
    assert prompt["remaining"] == 2 and prompt["suggestion"] == "关注需求量。"
    feedback, error = prompt["feedback"]
    assert feedback["id"] == "P01" and feedback["rule"] == WINNER
    assert feedback["totals"]["distance"] == [
        baseline["distance"],
        win["trial"]["evaluation"]["distance"],
    ]
    assert error == {"id": "P02", "error": "invalid_response"}


def test_loser_is_feedback_only_and_ties_keep_original(repo):
    trials = Trials(repo, git(repo, "rev-parse", "HEAD"))
    baseline = trials.evaluate(trials.base, BASELINE_RULE, DEV_SEEDS)
    events = []
    agent = FixedAgent(("demand", "demand", ["+", BASELINE_RULE, 0]))
    best = search(trials=trials, agent=agent, baseline=baseline, emit=events.append)
    assert best == trials.base
    loss, duplicate, tie = events[1::2]
    assert [e["verdict"] for e in (loss, duplicate, tie)] == [
        "rejected",
        "duplicate",
        "tie",
    ]
    request = json.loads(tie["receipt"]["prompt"].splitlines()[-1])
    assert request["parent"] == request["incumbent"] == best
    first, error = request["feedback"]
    assert first["id"] == "P01" and first["reason"] == "extra_vehicle"
    assert first["totals"]["vehicles"] == [26, 27]
    assert first["vehicles"][1] > first["vehicles"][0]
    assert error == {"id": "P02", "error": "duplicate"}


def test_failed_regression_stops_with_receipt_and_no_sensitive_logs(repo):
    (repo / "tests/test_baseline.py").write_text(
        'def test_regression():\n    print("private example")\n    assert False\n'
    )
    git(repo, "commit", "-qam", "failing regression")
    trials = Trials(repo, git(repo, "rev-parse", "HEAD"))
    baseline = trials.evaluate(trials.base, BASELINE_RULE, DEV_SEEDS)
    events = []
    with pytest.raises(ValueError, match="regression_failed"):
        search(trials=trials, agent=FixedAgent(), baseline=baseline, emit=events.append)
    started, failed = events
    assert started["phase"] == "started" and failed["phase"] == "finished"
    assert (
        failed["verdict"] == "regression_failed" and failed["receipt"]["status"] == "ok"
    )
    assert failed["trial"] is None and failed["regression"]["exit"] == 1
    assert "private example" not in json.dumps(failed)


def test_reject_non_development_baseline_before_grant(repo):
    trials = Trials(repo, git(repo, "rev-parse", "HEAD"))
    baseline = trials.evaluate(trials.base, BASELINE_RULE, [101])
    events = []
    with pytest.raises(ValueError, match="development_only"):
        search(trials=trials, agent=FixedAgent(), baseline=baseline, emit=events.append)
    assert not events
