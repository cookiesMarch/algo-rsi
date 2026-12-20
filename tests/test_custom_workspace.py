import json
from functools import partial
from threading import Event

import pytest

from algo_rsi.agent import CodexAgent
from algo_rsi.custom import engine
from algo_rsi.custom import workspace as custom
from algo_rsi.custom.strategy import PRESETS
from algo_rsi.limits import MAX_ATTEMPTS, MAX_SEARCH_CALLS, MAX_SOURCE_BYTES
from algo_rsi.server import Problem, Workspace


def test_uploaded_files_are_bound_and_consent_is_required(tmp_path, monkeypatch):
    app = Workspace(tmp_path / "repo", tmp_path / "out", None)
    state = app.read("/api/custom/state", {})
    data = state["sample"]

    def submit(body):
        return app.write("/api/custom/plan", body)

    plan = submit(data)
    assert plan["baseline"]["score"] == 128
    other = submit(dict(data, format="json", text=state["sampleJson"]))
    assert plan["datasetSha256"] == other["datasetSha256"]
    request = {"ticket": other["ticket"], "confirm": other["token"], "consent": True}
    entered = Event()

    def wait_stop(**kwargs):
        entered.set()
        for _ in range(50):
            if kwargs["stop"]():
                return kwargs["algorithm"]
            Event().wait(0.02)
        raise AssertionError("missing stop")

    monkeypatch.setattr(custom, "evolve", wait_stop)
    for change in [{"consent": 1}, {"consent": False}, {"ticket": plan["ticket"]}]:
        with pytest.raises(Problem):
            app.write("/api/custom/start", request | change)
    run = app.write("/api/custom/start", request)
    assert entered.wait(timeout=5)
    with pytest.raises(Problem):
        app.write("/api/custom/start", request)
    app.write("/api/custom/stop", run)
    app.uploads.worker.join(timeout=10)
    result = app.read("/api/custom/run", {"id": [run["id"]]})
    assert result["status"] == "stopped" and result["bestSource"] == data["algorithm"]
    assert app.write("/api/custom/verify", run) == {"verified": True}


def test_invalid_upload_cancels_confirmation(tmp_path):
    app = Workspace(tmp_path / "repo", tmp_path / "out", None)
    sample = custom.samples()["sample"]
    plan = app.write("/api/custom/plan", sample)
    for changes in [
        {"algorithm": "import os"},
        {"limit": True},
        {"format": "xls"},
        {"evaluator": "def evaluate(case, result):\n    return None"},
        {"text": "[]"},
        {"direction": "minimize"},
        {"mode": "fixture"},
    ]:
        with pytest.raises(Problem):
            app.write("/api/custom/plan", sample | changes)
    with pytest.raises(Problem):
        app.write(
            "/api/custom/start",
            {"ticket": plan["ticket"], "confirm": plan["token"], "consent": True},
        )
    with pytest.raises(Problem):
        app.read("/api/custom/run", {"id": ["../x"]})


def test_measurement_and_offline_audit_are_independent(tmp_path):
    data = custom.samples()["sample"]
    record = custom.create(data, "a" * 32)
    folder = tmp_path / "run"
    folder.mkdir()
    custom.save(folder, record)
    assert not (folder / "best.py").exists()
    record["status"] = "completed"
    record["baseline"]["score"] = -1
    custom.save(folder, record)
    with pytest.raises(ValueError):
        custom.verify(folder)
    path = folder / "record.json"
    payload = json.loads(path.read_text())
    payload["best"] = "P05"
    path.write_text(json.dumps(payload))
    with pytest.raises(ValueError):
        custom.load(folder)


def test_custom_plan_checks_attempts_and_utf8_bytes():
    sample = custom.samples()["sample"]
    assert sample["limit"] == 2 and sample["policy"] == "attempts"
    extended = {"limit": MAX_ATTEMPTS}
    for key in ("algorithm", "evaluator"):
        source = sample[key] + "# 中文"
        extended[key] = source + "x" * (MAX_SOURCE_BYTES - len(source.encode()))
        assert len(extended[key].encode()) == MAX_SOURCE_BYTES
    plan = custom.create(sample | extended, "one")
    assert plan["baseline"]["score"] == 128
    assert plan["token"] != custom.create(sample, "two")["token"]
    for invalid in [
        {"limit": 0},
        {"limit": MAX_ATTEMPTS + 1},
        {"limit": True},
        {"limit": "5"},
        {"policy": None},
        {"algorithm": extended["algorithm"] + "x"},
        {"evaluator": extended["evaluator"] + "x"},
    ]:
        with pytest.raises(ValueError):
            custom.create(sample | extended | invalid, "invalid")

    del sample["policy"]
    assert custom.create(sample, "old")["rules"] != plan["rules"]
    for invalid in [{"limit": 5}, {"algorithm": extended["algorithm"]}]:
        with pytest.raises(ValueError):
            custom.create(sample | invalid, "old")


@pytest.mark.parametrize("with_holdout", [True, False])
def test_search_target_met_by_baseline_needs_no_model_or_holdout(
    tmp_path, monkeypatch, with_holdout
):
    monkeypatch.setattr(
        engine, "CodexAgent", partial(CodexAgent, executable=str(tmp_path / "no-codex"))
    )
    app = Workspace(tmp_path / "repo", tmp_path / "out", None)
    inputs = custom.samples()["sample"] | {
        "policy": "search",
        "strategy": dict(PRESETS["quick"], target=128),
    }
    if not with_holdout:
        del inputs["testFormat"], inputs["testText"]
    # Confirming a draft is separate from the scheduler's maximum iteration policy.
    assert (
        custom.create(inputs | {"limit": MAX_SEARCH_CALLS}, "max")["baseline"]["score"]
        == 128
    )
    with pytest.raises(ValueError):
        custom.create(inputs | {"limit": MAX_SEARCH_CALLS + 1}, "invalid")
    plan = app.write("/api/custom/plan", inputs)
    run = app.write(
        "/api/custom/start",
        {"ticket": plan["ticket"], "confirm": plan["token"], "consent": True},
    )
    app.uploads.worker.join(timeout=10)
    record = app.read("/api/custom/run", {"id": [run["id"]]})
    assert record["status"] == "completed" and record["stopReason"] == "target"
    assert record["events"] == [] and record["elites"] == ["P00"]
    assert record["generalization"]["reason"] == (
        "sealed" if with_holdout else "not_provided"
    )
    assert app.write("/api/custom/verify", run) == {"verified": True}
    folder = app.uploads.root / run["id"]
    tampered = custom.load(folder)
    del tampered["generalization"]
    custom.save(folder, tampered)
    with pytest.raises(ValueError):
        custom.verify(folder)


@pytest.mark.parametrize("during_prompt", [False, True])
def test_search_manual_stop_keeps_a_request_timestamp(tmp_path, monkeypatch, during_prompt):
    monkeypatch.setattr(
        engine, "CodexAgent", partial(CodexAgent, executable=str(tmp_path / "no-codex"))
    )
    entered, resume = Event(), Event()

    function = engine.build_prompt if during_prompt else engine.evolve

    def paused(**kwargs):
        entered.set()
        assert resume.wait(timeout=10)
        return function(**kwargs)

    if during_prompt:
        monkeypatch.setattr(engine, "build_prompt", paused)
    else:
        monkeypatch.setattr(custom, "evolve", paused)
    app = Workspace(tmp_path / "repo", tmp_path / "out", None)
    inputs = custom.samples()["sample"] | {
        "policy": "search",
        "strategy": PRESETS["quick"],
    }
    plan = app.write("/api/custom/plan", inputs)
    run = app.write(
        "/api/custom/start",
        {"ticket": plan["ticket"], "confirm": plan["token"], "consent": True},
    )
    try:
        assert entered.wait(timeout=5)
        app.write("/api/custom/stop", run)
    finally:
        resume.set()
        app.uploads.worker.join(timeout=10)
    folder = app.uploads.root / run["id"]
    record = custom.load(folder)
    assert record["status"] == "stopped" and record["stopReason"] == "manual"
    assert record["confirmedAt"] <= record["stopRequestedAt"] <= record["completedAt"]
    assert record["events"] == []
    assert custom.verify(folder) == {"verified": True}
    custom.save(folder, record | {"stopRequestedAt": "2999-01-01"})
    with pytest.raises(ValueError):
        custom.verify(folder)
    del record["stopRequestedAt"]
    custom.save(folder, record)
    with pytest.raises(ValueError):
        custom.verify(folder)


@pytest.mark.parametrize("failure", ["engine_error", "unpaired"])
def test_incomplete_search_preserves_record_and_releases_writer(
    tmp_path, monkeypatch, failure
):
    def interrupted(**kwargs):
        event = {"id": "P01", "parent": "P00", "phase": "started", "island": 1}
        kwargs["emit"](event)
        if failure == "engine_error":
            kwargs["emit"](
                event | {"phase": "finished", "verdict": failure, "receipt": None}
            )
        raise OSError("test local worker failure")

    monkeypatch.setattr(custom, "evolve", interrupted)
    app = Workspace(tmp_path / "repo", tmp_path / "out", None)
    inputs = custom.samples()["sample"] | {
        "policy": "search",
        "strategy": PRESETS["quick"],
    }
    plan = app.write("/api/custom/plan", inputs)
    run = app.write(
        "/api/custom/start",
        {"ticket": plan["ticket"], "confirm": plan["token"], "consent": True},
    )
    app.uploads.worker.join(timeout=10)
    record = app.read("/api/custom/run", {"id": [run["id"]]})
    assert record["status"] == "interrupted"
    assert record["events"][0]["phase"] == "started"
    assert len(record["events"]) == (2 if failure == "engine_error" else 1)
    assert record["selected"] == "P00"
    assert app.uploads.active is None
    with pytest.raises(Problem, match="实验中断"):
        app.write("/api/custom/verify", run)
    assert app.write("/api/custom/plan", inputs)["ticket"]
