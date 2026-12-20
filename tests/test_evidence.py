"""Check the shipped record without requiring its archived Git objects."""

import json
from hashlib import sha256
from pathlib import Path

from algo_rsi.experiment import snapshot
from algo_rsi.experiment.records import digest

EVIDENCE = Path(__file__).resolve().parents[1] / "evidence"


def test_failed_request_keeps_its_original_receipt_and_decision():
    folder = EVIDENCE / "failed-01"
    state = snapshot(folder)
    experiment = state["experiment"]
    decision = state["decision"]
    started, finished = state["events"]
    receipt = finished["receipt"]

    assert experiment["mode"] == "codex"
    assert state["attempts"] == 1
    assert (started["phase"], finished["phase"]) == ("started", "finished")
    assert started["id"] == finished["id"] == "P01"
    assert (
        started["parent"] == started["incumbent"] == state["best"] == decision["base"]
    )
    assert state["status"] == "blocked"
    assert (
        decision["reason"]
        == finished["verdict"]
        == receipt["status"]
        == "invalid_events"
    )
    assert finished["trial"] is None
    assert state["freeze"] is decision["holdout"] is decision["patchSha256"] is None
    assert not (folder / "candidates").exists()
    assert sha256(receipt["prompt"].encode()).hexdigest() == receipt["prompt_sha256"]
    assert decision["experimentDigest"] == digest(experiment)
    assert decision["eventsDigest"] == digest(state["events"])
    assert decision["baselineDigest"] == digest(state["baseline"])
    assert (folder / "decision.sha256").read_text() == digest(decision)


def test_default_replay_has_two_real_trials_and_feedback_in_the_second_prompt():
    folder = EVIDENCE / "demo"
    state = snapshot(folder)
    decision = state["decision"]
    first, second = [event for event in state["events"] if event["phase"] == "finished"]
    receipts = [first["receipt"], second["receipt"]]
    assert state["experiment"]["mode"] == "codex"
    assert state["attempts"] == 2
    assert [receipt["status"] for receipt in receipts] == ["ok", "ok"]
    assert receipts[0]["response"]["rule"] != receipts[1]["response"]["rule"]
    actual_input = json.loads(receipts[1]["prompt"].splitlines()[-1])
    assert actual_input["feedback"] == second["feedback"] == [first["feedbackOut"]]
    assert actual_input["parent"] == second["parent"] == decision["base"]
    assert actual_input["incumbent"] == second["incumbent"] == decision["base"]
    for event, receipt in zip((first, second), receipts, strict=True):
        trial = event["trial"]
        score = trial["evaluation"]
        assert score["valid"] and score["calls"] > 0 and len(score["cases"]) == 6
        assert trial["regression"]["exit"] == 0
        assert (
            sha256(receipt["prompt"].encode()).hexdigest() == receipt["prompt_sha256"]
        )
        for name in ("diff", "patch"):
            path = folder / "candidates" / event["id"] / name
            assert path.read_text() == trial[name]
    assert state["best"] == decision["base"]
    assert (state["status"], decision["reason"]) == ("rejected", "no_winner")
    assert state["freeze"] is decision["holdout"] is decision["patchSha256"] is None
    assert decision["eventsDigest"] == digest(state["events"])
    assert (folder / "decision.sha256").read_text() == digest(decision)
