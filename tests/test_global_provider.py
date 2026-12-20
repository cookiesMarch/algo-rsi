"""The provider boundary is exercised with two offline CLI stand-ins."""

import os
import sys
import tomllib

import pytest
from test_overview_store import _launch, _preview, reports  # noqa: F401
from test_project_search import TASK, app, configured, inspect_and_plan  # noqa: F401

from algo_rsi.agent import provider, routing, settings
from algo_rsi.custom.strategy import PRESETS
from algo_rsi.projects import history, search
from algo_rsi.server import Problem


@pytest.fixture
def local(tmp_path, monkeypatch):
    path = tmp_path / "config.toml"
    monkeypatch.setenv("ALGO_RSI_CONFIG", str(path))
    monkeypatch.delenv(routing.ENV, raising=False)
    monkeypatch.delenv("QODER_PERSONAL_ACCESS_TOKEN", raising=False)
    monkeypatch.delenv("QODER_SERVICE_ACCOUNT_KEY", raising=False)
    monkeypatch.setenv("PATH", str(tmp_path) + os.pathsep + os.defpath)
    cli = tmp_path / "qodercli"
    cli.write_text(
        f"#!{sys.executable} -S\n"
        + r"""
import json, pathlib, sys
if "--list-models" in sys.argv:
    print('MODEL\nmock-a\nmock-b\nDeepSeek-Flash\nQwen4-Max')
    sys.exit()
m=sys.argv[sys.argv.index("-m")+1]
text=sys.stdin.read()
with pathlib.Path(__file__).with_name("calls").open("a") as f:print(m,file=f)
if text.startswith("只发"):
    data={}
else:
    x=json.loads(text.splitlines()[-1])
    if "message" in x:
        data=dict(definition=x["definition"],answer="请核对",questions=["确定目标？"],checker="",evaluator="")
    else:
        i=int(x["id"][1:])
        data=dict(hypothesis="change",changes={"helper.py#module":f"def bonus():\n    return {i}\n"})
print(json.dumps(dict(type="result",subtype="success",num_turns=1,is_error=False,model=m,result=json.dumps(data))))
"""
    )
    cli.chmod(0o700)
    (tmp_path / "codex").symlink_to(sys.executable)
    path.write_text('[llm.qoder]\nmodel="mock-a"\n')
    return path


def test_switch_is_host_only_and_atomic(local, monkeypatch, capsys):
    assert settings.current().provider == "codex"
    local.write_text(
        '[other]\nkeep = "original"\n[llm.qoder]\nmodel="mock-b"\nweights={"mock-a"=8,"mock-b"=2}\n'
    )
    settings.main(["model", "use", "qoder"])
    settings.main(["model", "status"])
    assert "mock-b" in capsys.readouterr().out
    saved = routing.snapshot()
    assert (
        saved["weights"] == {"mock-a": 8, "mock-b": 2} and saved["provider"] == "qoder"
    )
    settings.main(["model", "use", "codex"])
    assert tomllib.loads(local.read_text())["other"] == {"keep": "original"}
    assert settings.current().weights == {"gpt-6.1-terra": 90, "gpt-6.2-sol": 10}
    assert routing.pick(saved, 2) in saved["weights"]
    from algo_rsi.agent import qoder

    monkeypatch.setattr(qoder, "list_models", lambda _: [])
    before = local.read_bytes()
    with pytest.raises(ValueError, match="可用模型"):
        settings.use("qoder")
    assert local.read_bytes() == before
    local.write_text('[llm]\nprovider="qoder"\n')
    with pytest.raises(ValueError, match="可用模型"):
        routing.snapshot()


def test_frozen_choice_and_replay(local, app, tmp_path):  # noqa: F811
    settings.use("qoder")
    request = inspect_and_plan(
        app,
        limit=2,
        strategy=PRESETS["quick"]
        | {"qualitySearch": True, "searchMode": "adaptive", "iterations": 2},
    )
    settings.use("codex")
    run = app.write("/api/projects/start", request)
    app.projects.worker.join(timeout=18)
    folder = app.projects.folder(run["id"])
    record = history.load(folder)
    assert record["mode"] == record["modelPolicy"]["provider"] == "qoder"
    assert record["status"] == "completed" and len(record["events"]) == 2, record[
        "reason"
    ]
    for event in record["events"]:
        receipt = history.select(folder, record, event["id"])["receipt"]
        assert (
            receipt["provider"] == "qoder"
            and receipt["model"] == event["requestedModel"] == "mock-a"
        )
        assert receipt["status"] == "ok" and event["evaluation"]["valid"]
        assert not provider.matches_model(receipt, "mock-a", provider="codex")
    assert (tmp_path / "calls").read_text().splitlines() == ["mock-a"] * 2
    assert not (tmp_path / "models").exists()
    local.write_text("bad toml")
    (tmp_path / "qodercli").unlink()
    assert search.verify(folder) == {"verified": True}


def test_assistant_freezes_conversation_and_requires_exact_preview(local, app):  # noqa: F811
    settings.use("qoder")
    cfg = configured(app.write("/api/projects/inspect", {"files": TASK}))
    prepared = app.write(
        "/api/assistant/prepare", {"unified": True, "files": TASK, "config": cfg}
    )
    body = {
        "session": prepared["session"],
        "definition": prepared["definition"],
        "mode": "chat",
        "message": "Is this clear?",
        "turn": 1,
        "consent": False,
        "confirmed": False,
        "action": "reuse",
        "soft": "",
        "sample": False,
        "read": [],
    }
    preview = app.write("/api/assistant/preview", body)
    assert preview["provider"] == "qoder" and preview["model"] == "mock-a"
    settings.use("codex")
    with pytest.raises(Problem, match="预览"):
        app.write("/api/assistant/turn", body | {"consent": True, "message": "Other"})
    result = app.write("/api/assistant/turn", body | {"consent": True})
    assert result["provider"] == "qoder" and result["model"] == "mock-a"
    assert result["answer"] == "请核对"


def test_report_preview_binds_provider_and_avoids_second_call(local, reports):  # noqa: F811
    service, folder, record, _ = reports
    first = _preview(service, folder, record)
    assert first["provider"] == "codex"
    settings.use("qoder")
    with pytest.raises(ValueError, match="重新预览"):
        _launch(service, folder, record, first["token"])
    current = _preview(service, folder, record)
    assert current["provider"] == "qoder" and current["model"] == "mock-a"
    assert _launch(service, folder, record, current["token"])["status"] == "ready"
    assert _launch(service, folder, record, current["token"])["status"] == "ready"
    assert (local.parent / "calls").read_text().splitlines() == ["mock-a"]
    saved = service._read(record["id"])
    assert saved["provider"] == "qoder" and saved["receipt"]["model"] == "mock-a"


def test_qoder_defaults_are_exact_and_both_required(local, monkeypatch):
    from algo_rsi.agent import qoder

    local.unlink()
    selected = settings.use("qoder")
    assert selected.model == "DeepSeek-Flash"
    assert selected.weights == {"DeepSeek-Flash": 90, "Qwen4-Max": 10}
    assert routing.snapshot()["weights"] == selected.weights
    settings.use("codex")
    monkeypatch.setattr(qoder, "list_models", lambda _: ["DeepSeek-Flash", "Auto"])
    with pytest.raises(ValueError, match="目录"):
        settings.use("qoder")
    assert settings.current().provider == "codex"


@pytest.mark.parametrize("recover", [True, False])
def test_qoder_bounded_failure_and_audit(local, app, tmp_path, recover):  # noqa: F811
    cli = tmp_path / "qodercli"
    cli.write_text(
        cli.read_text().replace(
            "if text.startswith",
            f"""
if not {recover} or len(pathlib.Path(__file__).with_name('calls').read_text().splitlines()) == 1:
    print(json.dumps(dict(type="result",subtype="error_max_turns",num_turns=1,is_error=True,
        errors=["Reached maximum number of turns (1)"],error_code=47902)))
    sys.exit(1)
if text.startswith""",
        )
    )
    settings.use("qoder")
    request = inspect_and_plan(
        app,
        limit=6,
        strategy=PRESETS["quick"]
        | {"iterations": 6, "qualitySearch": True, "searchMode": "adaptive"},
    )
    request["confirmLimit"] = 6
    run = app.write("/api/projects/start", request)
    app.projects.worker.join(timeout=22)
    folder = app.projects.folder(run["id"])
    record = history.load(folder)
    events = record["events"]
    assert events[0]["verdict"] == "invalid_response"
    assert len(events) == len((tmp_path / "calls").read_text().splitlines())
    if recover:
        assert len(events) == 6 and events[-1]["evaluation"]["valid"]
    else:
        assert 4 <= len(events) <= 5 and record["status"] == "blocked"
    assert search.verify(folder) == {"verified": True}
