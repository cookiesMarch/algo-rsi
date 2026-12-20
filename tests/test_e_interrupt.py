"""Exercise controller interruption with a saved provider reply, fully offline."""

import json
from hashlib import sha256
from threading import Lock
from types import SimpleNamespace

import pytest
from test_e_discovery import _cases_for_development, fake_solve

from algo_rsi.agent import routing
from algo_rsi.experiment.records import digest, save
from algo_rsi.projects import gh_b, gh_e, gh_e_runner, history, search, workspace


@pytest.mark.parametrize("fault", ["evaluator", "worker", "missing_receipt"])
def test_interrupted_e_turn_preserves_paid_attempt(tmp_path, monkeypatch, fault):
    files, cfg = gh_e._reference()
    placeholder = json.dumps([{"case": "NEVER_OPEN"}])
    files = files | {cfg["test"]: placeholder}
    monkeypatch.setattr(gh_e, "PROJECT_SHA", digest(files))
    monkeypatch.setattr(gh_e, "TEST_SHA", sha256(placeholder.encode()).hexdigest())
    monkeypatch.setattr(gh_b, "_cases", _cases_for_development)
    monkeypatch.setattr(gh_e_runner, "check_environment", lambda: None)
    monkeypatch.setattr(gh_e_runner, "solve", fake_solve)
    strategy = json.loads(files["strategy.json"])["strategy"]
    plan = search.prepare(files, cfg, strategy, 3, model_policy=routing.snapshot())
    folder = tmp_path / ("b" * 32)
    record = search.begin(folder, files, plan)
    requests = []
    receipts = []
    temporary = []

    class FakeController:
        def __init__(self, path):
            self.path = path
            temporary.append(path)

        def start(self):
            pass

        def stop(self):
            pass

        async def run_evolution(self, *, start_iteration, max_iterations):
            requests.append((start_iteration, max_iterations))
            path = self.path / "P01"
            grant = history.raw(self.path, "grant.json")
            assert grant["id"] == "P01"
            save(path / "started.json", "P01")
            if fault == "missing_receipt":
                raise RuntimeError("worker did not finish the call")
            response = {
                "hypothesis": "已完成的模型回复",
                "changes": {"mock": "measured never"},
            }
            prompt = plan["promptPreview"]
            receipt = {
                "prompt": prompt,
                "prompt_sha256": sha256(prompt.encode()).hexdigest(),
                "status": "ok",
                "requested_model": grant["requestedModel"],
                "model": None,
                "usage": {"output_tokens": 5},
                "elapsed_ms": 8,
                "response": response,
                "response_text": json.dumps(response),
            }
            save(path / "receipt.json", receipt)
            receipts.append(receipt)
            if fault == "evaluator":
                save(path / "nativeUnavailable.json", True)
                return
            raise RuntimeError("worker exited after receipt")

    monkeypatch.setattr(
        search, "controller_for", lambda path, *args, **kwargs: FakeController(path)
    )
    monkeypatch.setattr(workspace, "codex", lambda model: object())
    projects = object.__new__(workspace.Projects)
    projects.app = SimpleNamespace(guard=Lock(), data=tmp_path)
    projects.runs = {record["id"]: workspace._Run(None)}
    projects.active = record["id"]
    projects.execute(folder, files, record)

    assert requests == [(1, 1)] and not temporary[0].exists()
    saved = history.load(folder)
    assert saved["status"] == "interrupted"
    assert saved["stopReason"] == "engine_error"
    assert saved["best"] == saved["selected"] == "P00" and saved["elites"] == ["P00"]
    assert saved["testReport"] is None
    assert len(saved["events"]) == 1
    attempt = saved["events"][0]
    assert attempt["id"] == "P01" and attempt["parent"] == "P00"
    assert attempt["phase"] == "finished" and attempt["verdict"] == "interrupted"
    assert attempt["providerStarted"] is True
    assert attempt["receiptPreserved"] is bool(receipts)
    assert ("已保存模型回执" if receipts else "未收到完整模型回执") in saved["reason"]
    assert saved["reason"] == attempt["reason"]
    detail = history.select(folder, saved, "P01")
    assert detail["receipt"] == (receipts[0] if receipts else None)
    assert detail["sha"] is None and detail["sources"] == {}
    assert attempt["at"] <= saved["completedAt"]
    with pytest.raises(ValueError, match="没有生成可用代码"):
        history.download(folder, saved, "P01")
