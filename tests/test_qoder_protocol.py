"""Offline CLI protocol probes. The child's entire implementation is in this file."""

import hashlib
import json
import sys
from dataclasses import replace
from pathlib import Path

import pytest

from algo_rsi.agent import qoder
from algo_rsi.agent.qoder import QoderAgent, list_models
from algo_rsi.rules import RuleError

MODEL = "test_model-1.0"
PROMPT = "评测方案。\nA prompt with quotes '\" and spaces"
SUCCESS = {
    "type": "result",
    "subtype": "success",
    "num_turns": 1,
    "is_error": False,
    "result": '{"answer":42}',
    "session_id": "private",
}


def cli(tmp_path, result=SUCCESS, *, tail=""):
    path = tmp_path / "mock-cli"
    lines = result if isinstance(result, str) else json.dumps(result)
    path.write_text(f"""#!{sys.executable} -S
import json, os, pathlib, sys, time
with pathlib.Path(__file__).with_name("calls").open("a") as log:
    print(json.dumps(dict(env=sorted(os.environ), argv=sys.argv[1:],
        home=os.getenv("HOME"), cwd=os.getcwd(), files=os.listdir(),
        prompt=sys.stdin.read())), file=log)
print({lines!r}, flush=True)
{tail}
""")
    path.chmod(0o700)
    return str(path)


def single_call(tmp_path):
    return json.loads((tmp_path / "calls").read_text())


def test_exact_one_prompt_from_clean_home_and_no_tool_or_session(tmp_path, monkeypatch):
    for key in (
        "CODEX_HOME",
        "QODER_MODEL",
        "QODER_SESSION_ID",
        "SECRET",
        "QODER_CONFIG_DIR",
    ):
        monkeypatch.setenv(key, "private")
    monkeypatch.setenv("QODER_PERSONAL_ACCESS_TOKEN", "private")
    result = SUCCESS | {
        "modelUsage": {MODEL: {"webSearchRequests": 0}},
        "usage": {"input_tokens": 21, "output_tokens": 4, "cache_read_input_tokens": 3},
    }
    agent = QoderAgent(MODEL, cli(tmp_path, result))
    receipt = replace(agent, timeout=5).request(PROMPT, json.loads)
    call = single_call(tmp_path)
    assert call["prompt"] == PROMPT == receipt["prompt"]
    assert not call["files"]
    assert not Path(call["cwd"]).exists() and not Path(call["home"]).exists()
    assert not set(call["env"]) & {
        "CODEX_HOME",
        "QODER_MODEL",
        "QODER_SESSION_ID",
        "SECRET",
        "QODER_CONFIG_DIR",
    }
    assert "QODER_PERSONAL_ACCESS_TOKEN" in call["env"]
    args = call["argv"]
    assert "--max-turns" not in args
    assert PROMPT not in args
    assert {"-p", "--strict-mcp-config", "--no-session-persistence"} <= set(args)
    for key, expected in {
        "--tools": "",
        "--setting-sources": "",
        "--max-model-request-retries": "0",
        "-m": MODEL,
        "-o": "stream-json",
    }.items():
        assert args[args.index(key) + 1] == expected
    assert json.loads(args[args.index("--mcp-config") + 1]) == {"mcpServers": {}}
    assert Path(args[args.index("--config-dir") + 1]).is_relative_to(call["home"])
    assert not set(args) & {
        "--continue",
        "--resume",
        "--dangerously-skip-permissions",
        "--add-dir",
    }
    assert receipt["provider"] == "qoder"
    assert receipt["prompt_sha256"] == hashlib.sha256(PROMPT.encode()).hexdigest()
    assert receipt["status"] == "ok"
    assert receipt["model"] == receipt["requested_model"] == MODEL
    assert receipt["usage"] == {
        "input_tokens": 21,
        "output_tokens": 4,
        "cached_input_tokens": 3,
    }
    assert receipt["response"] == {"answer": 42}
    assert receipt["response_text"] == SUCCESS["result"]
    assert "private" not in json.dumps(receipt)


def test_unknown_model_and_usage_not_invented(tmp_path):
    receipt = QoderAgent(MODEL, cli(tmp_path)).request(PROMPT, json.loads)
    assert receipt["status"] == "ok"
    assert receipt["model"] is receipt["usage"] is None


@pytest.mark.parametrize(
    "result,status",
    [
        ({"type": "assistant"}, "invalid_events"),
        ({"num_turns": True}, "invalid_events"),
        ({"num_turns": 0}, "invalid_events"),
        ({"num_turns": -1}, "invalid_events"),
        ({"is_error": True, "errors": ["quota private"]}, "quota"),
        ({"subtype": "error_during_execution", "errors": ["private"]}, "cli_error"),
        ({"modelUsage": {MODEL: {}, "other": {}}}, "invalid_events"),
        ({"model": MODEL, "modelUsage": {"other": {}}}, "invalid_events"),
        ({"model_usage": {"other": {}}}, "cli_error"),
        ({"modelUsage": {MODEL: {}}, "model_usage": {"other": {}}}, "invalid_events"),
        ({"error_code": 429}, "quota"),
        ({"result": "null"}, "invalid_response"),
        ({"modelUsage": {MODEL: {"webSearchRequests": 1}}}, "tool_use"),
        ({"usage": {"server_tool_use": {"web_fetch_requests": 1}}}, "tool_use"),
        ({"usage": {"server_tool_use": {"web_search_requests": 1}}}, "tool_use"),
        ({"modelUsage": {MODEL: {"webFetchRequests": 1}}}, "tool_use"),
        ({"tool_calls": [{"type": "read"}]}, "tool_use"),
        ({"permission_denials": [{}]}, "tool_use"),
        ({"usage": {"input_tokens": -1}}, "invalid_events"),
        ({"model": "other"}, "cli_error"),
        ({"modelUsage": {"other": {}}}, "cli_error"),
        ({"result": ""}, "invalid_events"),
        ({"result": "non-json private"}, "invalid_response"),
        ("unknown private", "invalid_events"),
        ('{"type":"result","type":"other"}', "invalid_events"),
        (json.dumps(SUCCESS) + "\n" + json.dumps(SUCCESS), "invalid_events"),
    ],
)
def test_only_one_valid_result(monkeypatch, result, status):
    event = SUCCESS | result if isinstance(result, dict) else result
    monkeypatch.setattr(
        qoder,
        "_run",
        lambda *_: json.dumps(event) if isinstance(event, dict) else event,
    )
    receipt = QoderAgent(MODEL, "fake").request(PROMPT, json.loads)
    assert receipt["status"] == status
    assert receipt["response"] is receipt["response_text"] is None
    assert "private" not in json.dumps(receipt)
    if receipt["model"] == "other":
        assert receipt["diagnostic"]["event"].endswith("/model_mismatch")


def test_decode_rejection_and_transport_failures(tmp_path):
    def reject(_):
        raise RuleError("duplicate")

    assert (
        QoderAgent(MODEL, cli(tmp_path)).request(PROMPT, reject)["status"]
        == "duplicate"
    )
    missing = QoderAgent(MODEL, str(tmp_path / "missing"))
    assert missing.request(PROMPT, json.loads)["status"] == "unavailable"


@pytest.mark.parametrize(
    "tail,status",
    [
        ("time.sleep(5)", "timeout"),
        ("print('private ' * 500, file=sys.stderr)", "output_limit"),
        ("sys.exit('Not logged in. private')", "auth"),
        ("sys.exit('429 private')", "quota"),
        ("sys.exit(1)", "cli_error"),
    ],
)
def test_failure_counts_once_without_retaining_diagnostics(tmp_path, tail, status):
    agent = QoderAgent(MODEL, cli(tmp_path, tail=tail), timeout=0.8, output_limit=512)
    receipt = agent.request(PROMPT, json.loads)
    single_call(tmp_path)
    assert receipt["status"] == status
    assert "private" not in json.dumps(receipt)
    assert receipt["response_text"] is None


@pytest.mark.parametrize(
    "raw,models",
    [
        ("", []),
        ("MODEL\nDeepSeek-Flash\nQwen4-Max", ["DeepSeek-Flash", "Qwen4-Max"]),
        ([], []),
        ([MODEL, MODEL], [MODEL]),
        ({"models": [{"id": MODEL}, {"id": "test-2"}]}, [MODEL, "test-2"]),
        ([{"id": MODEL, "available": False}, {"id": "test-2", "disabled": True}], []),
    ],
)
def test_list_is_not_a_model_request(tmp_path, raw, models):
    assert list_models(cli(tmp_path, raw)) == models
    call = single_call(tmp_path)
    assert (
        not call["prompt"]
        and "--list-models" in call["argv"]
        and "-p" not in call["argv"]
    )


@pytest.mark.parametrize(
    "raw",
    [
        "unavailable",
        "1.1.104",
        MODEL + "\ntest-2",
        "Warning: no models available",
        ["--resume"],
        {"error": "private"},
        "null",
    ],
)
def test_unrecognized_catalog_rejected(monkeypatch, raw):
    monkeypatch.setattr(
        qoder, "_run", lambda *_: json.dumps(raw) if not isinstance(raw, str) else raw
    )
    with pytest.raises(ValueError):
        list_models("fake")


def test_catalog_unavailable_and_validation(tmp_path):
    with pytest.raises(ValueError, match="认证失败"):
        list_models(cli(tmp_path, "", tail="sys.exit('Not logged in. private')"))
    for field, value in (
        ("model", "-m"),
        ("model", "../other"),
        ("model", ""),
        ("timeout", 91),
        ("output_limit", 0),
    ):
        with pytest.raises(ValueError):
            replace(QoderAgent(MODEL, "fake"), **{field: value})


def test_completed_launcher_does_not_leave_a_worker(tmp_path):
    import time

    marker = tmp_path / "orphan"
    child = (
        f"import time,pathlib; time.sleep(.35); pathlib.Path({str(marker)!r}).touch()"
    )
    tail = f"""
import subprocess
subprocess.Popen([sys.executable, "-S", "-c", {child!r}],
    stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
"""
    result = QoderAgent(MODEL, cli(tmp_path, tail=tail)).request(PROMPT, json.loads)
    assert result["status"] == "ok"
    time.sleep(0.6)
    assert not marker.exists()


def test_login_only_without_user_configuration(tmp_path, monkeypatch):
    root = tmp_path / "profile"
    root.mkdir()
    auth = root / ".auth"
    auth.mkdir(mode=0o700)
    (root / "settings.json").write_text("private")
    monkeypatch.setenv("QODER_CONFIG_DIR", str(root))
    tail = f"""
config=pathlib.Path(sys.argv[sys.argv.index('--config-dir')+1])
assert list(config.iterdir()) == [config/'.auth']
assert (config/'.auth').resolve() == pathlib.Path({str(auth)!r})
"""
    assert list_models(cli(tmp_path, [MODEL], tail=tail)) == [MODEL]
    assert auth.is_dir()
    root.chmod(0o777)
    with pytest.raises(ValueError, match="认证"):
        list_models(cli(tmp_path, [MODEL]))
    root.chmod(0o700)
    auth.chmod(0o755)
    with pytest.raises(ValueError, match="认证"):
        list_models(cli(tmp_path, [MODEL]))
    single_call(tmp_path)


def test_stream_selection_is_not_an_invented_actual_model(tmp_path):
    frames = [
        {"type": "system", "subtype": "init", "model": MODEL},
        {
            "type": "assistant",
            "message": {
                "model": "dfmodel",
                "content": [{"type": "text", "text": "answer"}],
            },
        },
        SUCCESS | {"modelUsage": {"dfmodel": {}}, "total_credits": 0.25},
    ]

    def receive(events):
        payload = "\n".join(map(json.dumps, events))
        return QoderAgent(MODEL, cli(tmp_path, payload)).request(PROMPT, json.loads)

    receipt = receive(frames)
    assert receipt["model"] is None and receipt["cli_selection"] == MODEL
    assert receipt["usage_key"] == "dfmodel"
    assert receipt["status"] == "ok"
    assert receive(frames[1:])["status"] == "cli_error"
    assert (
        receive([frames[0] | {"model": "other"}, *frames[1:]])["status"] == "cli_error"
    )
    assert (
        receive([*frames[:-1], frames[-1] | {"model": "dfmodel"}])["status"]
        == "cli_error"
    )
    frames[1]["message"]["content"] = [{"type": "tool_use"}]
    assert receive(frames)["status"] == "tool_use"


def test_unicode_separator_is_data_not_a_new_frame():
    value = "first\u2028second\u0085third"
    raw = json.dumps(SUCCESS | {"result": value}, ensure_ascii=False)
    assert qoder._result(raw, {}) == value


def test_bounded_flash_thinking_keeps_other_models_unchanged(tmp_path):
    receipt = QoderAgent("DeepSeek-Flash", cli(tmp_path)).request(PROMPT, json.loads)
    assert receipt["status"] == "ok"
    args = single_call(tmp_path)["argv"]
    assert args[args.index("--thinking") + 1] == "disabled"
    other = tmp_path / "other"
    other.mkdir()
    QoderAgent("Qwen4-Max", cli(other)).request(PROMPT, json.loads)
    assert "--thinking" not in single_call(other)["argv"]


def test_nonzero_stream_rejects_ambiguous_or_tool_turns(tmp_path):
    rejected = {
        "type": "result",
        "subtype": "error_max_turns",
        "is_error": True,
        "num_turns": 1,
        "error_code": 47902,
        "errors": ["Reached maximum number of turns (1)"],
    }

    def send(*frames, stderr=""):
        raw = "\n".join(map(json.dumps, frames))
        return QoderAgent(
            MODEL, cli(tmp_path, raw, tail=f"sys.exit({stderr!r} or 1)")
        ).request(PROMPT, json.loads)

    safe = send(rejected)
    assert safe["status"] == "invalid_response"
    assert safe["diagnostic"]["reason"] == "turn_limit"
    assert safe["diagnostic"]["exitCode"] == 1
    assert safe["diagnostic"]["errorCode"] == 47902
    assert send(rejected, stderr="429 private")["status"] == "quota"
    assert send(rejected | {"errors": ["auth private"]})["status"] == "auth"
    assert send(rejected | {"permission_denials": [{}]})["status"] == "tool_use"
    assert (
        send(
            rejected
            | {"error_code": 503, "errors": [], "subtype": "error_during_execution"}
        )["status"]
        == "invalid_response"
    )
    assert send(rejected | {"error_code": 400})["status"] == "cli_error"
    assert send(rejected | {"model": "other"})["status"] == "cli_error"
    user = {"type": "user", "message": "private"}
    ambiguous = send(user, rejected)
    assert ambiguous["status"] == "invalid_events"
    assert ambiguous["diagnostic"]["events"] == ["user", "result/error_max_turns"]
    prohibited = send(
        {
            "type": "assistant",
            "message": {"content": [{"type": "tool_use", "input": "private"}]},
        },
        user,
        rejected,
    )
    assert prohibited["status"] == "tool_use"
    assert prohibited["diagnostic"]["errorCode"] == 47902
    assert "private" not in json.dumps([ambiguous, prohibited])


def test_optional_research_is_not_executed_or_persisted(tmp_path):
    from algo_rsi.projects import worker

    config = {
        "evaluator": "judge.py:evaluate",
        "entry": "solver.py:solve",
        "targets": ["solver.py#module"],
    }
    files = {"solver.py": "def solve(n): return n\n"}
    changes = {"solver.py#module": "def solve(n): return n+1\n"}
    data = {
        "hypothesis": "修改",
        "research": {
            "observation": "26 个",
            "mechanism": "private",
            "expected": "更好",
        },
        "changes": changes,
    }

    def run(text):
        return QoderAgent(MODEL, cli(tmp_path, SUCCESS | {"result": text})).request(
            PROMPT, lambda raw: worker.decode(raw, files, config, [], research={})
        )

    ok = run(json.dumps(data))
    assert ok["status"] == "ok" and ok["omitted"] == ["research"]
    assert "private" not in json.dumps(ok)
    assert (
        worker.decode(ok["response_text"], files, config, [], research={})
        == ok["response"]
    )
    assert run("oops")["diagnostic"]["reason"] == "json"
    assert (
        run(json.dumps(data | {"changes": {"solver.py#module": "def !"}}))[
            "diagnostic"
        ]["reason"]
        == "code"
    )
    out = run(json.dumps(data | {"changes": {"judge.py#module": "pass"}}))
    assert out["status"] == "cli_error" and out["diagnostic"]["reason"] == "permission"
    assert len((tmp_path / "calls").read_text().splitlines()) == 4


def test_multi_turn_text_is_one_final_candidate(tmp_path):
    text = {
        "type": "assistant",
        "message": {"content": [{"type": "text", "text": "draft"}]},
    }

    def receive(frames):
        raw = "\n".join(map(json.dumps, [*frames, SUCCESS | {"num_turns": 2}]))
        return QoderAgent(MODEL, cli(tmp_path, raw)).request(PROMPT, json.loads)

    ok = receive([text, text])
    assert ok["cliTurns"] == 2 and ok["response"] == {"answer": 42}
    assert "--max-turns" not in single_call(tmp_path)["argv"]
    assert receive([text, {"type": "user"}, text])["status"] == "invalid_events"
    assert (
        receive([text, {"type": "system", "subtype": "custom"}, text])["status"]
        == "invalid_events"
    )
    assert (
        receive(
            [
                text,
                {"type": "assistant", "message": {"content": [{"type": "tool_use"}]}},
                text,
            ]
        )["status"]
        == "tool_use"
    )


def test_localized_edit_cannot_touch_other_modules(tmp_path):
    from algo_rsi.projects import worker

    data = {
        "hypothesis": "edit",
        "edits": [{"region": "judge.py#module", "before": "a", "after": "b"}],
    }
    receipt = QoderAgent(
        MODEL, cli(tmp_path, SUCCESS | {"result": json.dumps(data)})
    ).request(
        PROMPT,
        lambda raw: worker.decode(
            raw, {}, {"targets": ["solver.py#module"]}, [], full=True
        ),
    )
    assert (
        receipt["status"] == "cli_error"
        and receipt["diagnostic"]["reason"] == "permission"
    )
