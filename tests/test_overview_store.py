import hashlib
import json
from concurrent.futures import ThreadPoolExecutor
from threading import Event

import pytest

from algo_rsi.projects import gh_e, history, overview, scope

KEY = "e" * 32
REPORT = {
    "title": "算法主题",
    "summary": "技术摘要",
    "stages": [],
    "recommendations": [],
}
EXACT_PROMPT = "只发已授权的算法改动与开发反馈"


@pytest.fixture
def reports(tmp_path, monkeypatch):
    files = scope.directory(gh_e.ROOT)
    record = {
        "id": KEY,
        "mode": "codex",
        "status": "completed",
        "completedAt": "2026-12-20T03:35:08+00:00",
        "study": gh_e.SPEC,
        "config": scope.manifest(files),
        "snapshot": gh_e.PROJECT_SHA,
        "events": [{"phase": "finished", "requestedModel": "gpt-6.1-terra"}],
    }
    folder = tmp_path / "projects" / KEY
    folder.mkdir(parents=True)
    history.store(folder, record)
    (folder / "snapshot.json").write_text(json.dumps(files), encoding="utf-8")
    monkeypatch.setattr(overview.technical, "build", lambda *_: {})
    monkeypatch.setattr(
        overview.technical, "local", lambda _: REPORT | {"title": "本地"}
    )
    monkeypatch.setattr(overview.technical, "prompt", lambda _: EXACT_PROMPT)
    monkeypatch.setattr(overview.technical, "decode", lambda *_: REPORT)
    service = overview.Overview(tmp_path, lambda _, message: ValueError(message))
    return service, folder, record, files


def _launch(service, folder, record, token):
    return service.action(
        "overview", {"id": KEY, "consent": True, "token": token}, folder, record
    )


def _preview(service, folder, record):
    return service.action("overview-preview", {"id": KEY}, folder, record)


def test_one_shot_durable_without_workspace_or_audit_mutation(reports, monkeypatch):
    service, folder, record, files = reports
    original = {path.name: path.read_bytes() for path in folder.iterdir()}
    entered, release = Event(), Event()
    calls = []

    class FakeProvider:
        def request(self, prompt, decode):
            calls.append(prompt)
            state = json.loads((service.root / f"{KEY}.json").read_bytes())
            assert state["status"] == "pending"
            assert state["prompt"] == prompt == EXACT_PROMPT
            entered.set()
            assert release.wait(timeout=10)
            return {
                "status": "ok",
                "requested_model": overview.MODEL,
                "model": None,
                "usage": None,
                "elapsed_ms": 42,
                "response": decode("ignored"),
                "prompt": prompt,
                "prompt_sha256": hashlib.sha256(prompt.encode()).hexdigest(),
            }

    def provider(model):
        assert model == "gpt-6.2-sol"
        return FakeProvider()

    monkeypatch.setattr(overview, "codex", provider)
    assert service.view(folder, record, files)["status"] == "local"
    assert "datasetRelation" not in service.view(
        folder, record | {"snapshot": "unregistered"}, files
    )
    assert not service.root.exists()
    preview = _preview(service, folder, record)
    assert preview["prompt"] == EXACT_PROMPT
    assert not calls
    with ThreadPoolExecutor() as threads:
        result = threads.submit(_launch, service, folder, record, preview["token"])
        try:
            assert entered.wait(timeout=10)
            assert service.view(folder, record, files)["status"] == "pending"
            assert (
                _launch(service, folder, record, preview["token"])["status"]
                == "pending"
            )
        finally:
            release.set()
        assert result.result()["report"] == REPORT
    restarted = overview.Overview(service.root.parent, service.problem)
    assert restarted.view(folder, record, files) == {
        "status": "ready",
        "report": REPORT,
        "canGenerate": False,
        "datasetRelation": "同族实例共用客户坐标和需求，复评考察同规模时间窗变化。",
    }
    assert _launch(service, folder, record, preview["token"])["status"] == "ready"
    with pytest.raises(ValueError, match="已发起"):
        _preview(restarted, folder, record)
    assert calls == [EXACT_PROMPT]
    assert {path.name: path.read_bytes() for path in folder.iterdir()} == original


def test_consent_and_exact_prompt_binding_fail_before_reservation(reports, monkeypatch):
    service, folder, record, files = reports
    calls = []
    monkeypatch.setattr(overview, "codex", calls.append)
    token = _preview(service, folder, record)["token"]
    with pytest.raises(ValueError, match="确认"):
        service.action(
            "overview", {"id": KEY, "consent": 1, "token": token}, folder, record
        )
    monkeypatch.setattr(overview.technical, "prompt", lambda _: "变更后需再次授权")
    with pytest.raises(ValueError, match="重新预览"):
        _launch(service, folder, record, token)
    private = record | {"snapshot": "0" * 64}
    assert service.view(folder, private, files)["canGenerate"] is False
    with pytest.raises(ValueError):
        _preview(service, folder, private)
    assert not calls
    assert not service.root.exists()


def test_terminal_failures_and_orphaned_reservations_are_not_retried(
    reports, monkeypatch
):
    service, folder, record, files = reports

    class Unavailable:
        calls = 0

        def request(self, *_):
            self.calls += 1
            return {"status": "quota"}

    provider = Unavailable()
    monkeypatch.setattr(overview, "codex", lambda _: provider)
    token = _preview(service, folder, record)["token"]
    assert _launch(service, folder, record, token)["status"] == "failed"
    assert _launch(service, folder, record, token)["status"] == "failed"
    journal = service.root / f"{KEY}.json"
    receipt = json.loads(journal.read_bytes())
    assert receipt["receipt"]["status"] == "quota"
    # Simulate process death after the reservation became durable but before its receipt.
    journal.write_text(json.dumps({"status": "pending"}), encoding="utf-8")
    assert service.view(folder, record, files)["status"] == "failed"
    assert _launch(service, folder, record, token)["status"] == "failed"
    assert provider.calls == 1


def test_cached_report_is_bound_to_evidence_and_validated(reports, monkeypatch):
    service, folder, record, files = reports
    service.root.mkdir()
    saved = {
        "status": "ready",
        "recordDigest": overview.digest(record),
        "report": REPORT,
    }
    journal = service.root / f"{KEY}.json"
    journal.write_text(json.dumps(saved), encoding="utf-8")
    revised = record | {"status": "stopped"}
    assert service.view(folder, revised, files)["status"] == "failed"

    def reject(*_):
        raise ValueError("unknown version reference")

    monkeypatch.setattr(overview.technical, "decode", reject)
    assert service.view(folder, record, files) == {
        "status": "failed",
        "report": REPORT | {"title": "本地"},
        "canGenerate": False,
        "datasetRelation": "同族实例共用客户坐标和需求，复评考察同规模时间窗变化。",
    }
    with pytest.raises(ValueError, match="已发起"):
        _preview(service, folder, record)
