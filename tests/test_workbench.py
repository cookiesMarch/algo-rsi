"""Attempt and source bounds used by both workbench entry points."""

import pytest

from algo_rsi.agent import CodexAgent
from algo_rsi.limits import MAX_ATTEMPTS, MAX_SOURCE_BYTES


def test_model_output_envelope_is_bounded():
    assert CodexAgent().output_limit == 256 * 1024
    assert CodexAgent(output_limit=768 * 1024).output_limit == 768 * 1024
    for limit in (True, 0, -1, 768 * 1024 + 1, 1.5):
        with pytest.raises(ValueError, match="invalid_output_limit"):
            CodexAgent(output_limit=limit)


def test_experiment_limits():
    assert MAX_ATTEMPTS == 50
    assert MAX_SOURCE_BYTES == 64 * 1024


def test_journal_loads_details_only_when_requested(tmp_path):
    from algo_rsi.custom import audit

    event = {
        "id": "P01",
        "phase": "finished",
        "source": "x" * 65536,
        "diff": "y" * 65536,
        "feedback": [],
        "receipt": {"status": "ok"},
        "elites": ["P01"],
        "evaluation": {"score": 5},
    }
    next_event = {**event, "id": "P02"}
    events = [event, next_event]
    compressed = [audit.persist_detail(tmp_path, e) for e in events]
    audit.save(tmp_path, {"events": compressed})
    assert (tmp_path / "record.json").stat().st_size < 1024
    assert audit.load(tmp_path)["events"] == events
    assert audit.load(tmp_path, pick="latest")["events"] == [compressed[0], next_event]
    assert audit.load(tmp_path, pick="P01")["events"] == [event, compressed[1]]
    assert audit.load(tmp_path, pick="")["events"] == compressed
    detail = tmp_path / (compressed[0]["detailHash"] + ".json")
    detail.write_bytes(b"{}")
    with pytest.raises(ValueError):
        audit.load(tmp_path)


def test_unchanged_index_does_not_reload_experiments(tmp_path, monkeypatch):
    from algo_rsi.custom import audit, workspace
    from algo_rsi.server import Workspace

    app = Workspace(tmp_path / "repo", tmp_path / "data", None)
    key = "a" * 32
    folder = app.uploads.root / key
    folder.mkdir(parents=True)
    record = audit.create(workspace.samples()["sample"], key)
    audit.save(folder, record)

    def revision():
        return next(
            r for r in app.read("/api/custom/state", {})["records"] if r["id"] == key
        )

    before = revision()
    calls = []

    def read(folder, **kwargs):
        calls.append(folder)
        return audit.load(folder, **kwargs)

    monkeypatch.setattr(workspace, "load", read)
    assert revision() == before and folder not in calls
    record["status"] = "completed"
    audit.save(folder, record)
    assert revision()["status"] == "completed" and folder in calls
