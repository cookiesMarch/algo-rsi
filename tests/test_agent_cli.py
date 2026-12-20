"""Exercise the adapter with a real subprocess, without contacting a model."""

import hashlib
import json
import sys
from pathlib import Path

import pytest

from algo_rsi.agent import CodexAgent, build_prompt

REQUEST = {
    "parent": "a" * 40,
    "incumbent": "a" * 40,
    "parent_rule": ["-", "second", "cost"],
    "remaining": 4,
    "feedback": [],
}
ANSWER = (
    '{"hypothesis": "优先需求大的客户可能减少车次。", "rule": ["+", "demand", "cost"]}'
)
USAGE = {"input_tokens": 103, "cached_input_tokens": 20, "output_tokens": 14}
EVENTS = [
    {"type": "thread.started", "thread_id": "private-session"},
    {"type": "turn.started"},
    {"type": "item.completed", "item": {"type": "reasoning", "text": "private"}},
    {"type": "item.completed", "item": {"type": "agent_message", "text": ANSWER}},
    {"type": "turn.completed", "usage": USAGE},
]


def fake(tmp_path: Path, events=EVENTS, *, tail: str = "") -> str:
    cli = tmp_path / "fake-codex"
    lines = "".join(json.dumps(event) + "\n" for event in events)
    cli.write_text(f"""#!{sys.executable} -S
import json, os, pathlib, sys, time
capture = pathlib.Path(__file__).with_name("capture")
with capture.open("a") as data:
    print(json.dumps({{
        "argv": sys.argv[1:], "prompt": sys.stdin.read(),
        "cwd": os.getcwd(), "files": os.listdir(), "env": sorted(os.environ),
    }}), file=data)
print({lines!r}, end="", flush=True)
{tail}
""")
    cli.chmod(0o700)
    return str(cli)


def test_one_private_call_and_replayable_receipt(tmp_path, monkeypatch):
    for key in (
        "OPENAI_API_KEY",
        "CODEX_API_KEY",
        "PYTHONPATH",
        "SECRET",
        "OPENAI_BASE_URL",
    ):
        monkeypatch.setenv(key, "private")
    agent = CodexAgent(executable=fake(tmp_path), model="example-model")
    receipt = agent.propose(**REQUEST)
    capture = json.loads((tmp_path / "capture").read_text())
    assert receipt["status"] == "ok"
    assert capture["prompt"] == build_prompt(**REQUEST) == receipt["prompt"]
    assert (
        receipt["prompt_sha256"]
        == hashlib.sha256(capture["prompt"].encode()).hexdigest()
    )
    assert receipt["response_text"] == ANSWER
    assert receipt["response"] == json.loads(ANSWER)
    assert receipt["usage"] == USAGE
    assert receipt["requested_model"] == "example-model"
    assert receipt["model"] is None
    assert "不使用工具" in capture["prompt"]
    assert receipt["elapsed_ms"] >= 0
    assert "private" not in json.dumps(receipt)
    assert not capture["files"]
    assert not Path(capture["cwd"]).exists()
    assert not set(capture["env"]) & {
        "OPENAI_API_KEY",
        "CODEX_API_KEY",
        "PYTHONPATH",
        "SECRET",
        "OPENAI_BASE_URL",
    }
    argv = capture["argv"]
    assert argv[0] == "exec" and argv[-1] == "-"
    disabled = {argv[i + 1] for i, name in enumerate(argv) if name == "--disable"}
    assert {"pets", "pets_creation"} <= disabled
    assert argv[argv.index("--sandbox") + 1] == "read-only"
    assert argv[argv.index("--model") + 1] == "example-model"
    assert {
        "--json",
        "--ephemeral",
        "--ignore-user-config",
        "--skip-git-repo-check",
        "--no-subagents",
        "features.shell_tool=false",
        "features.apps=false",
        "features.hooks=false",
        "features.view_image=false",
        "features.image_generation=false",
        "features.browser_use=false",
        "features.computer_use=false",
        "features.plugins=false",
        "features.sleep_tool=false",
        "features.code_mode_host=false",
        "features.multi_agent_v2=false",
        "features.goals=false",
        "features.skill_mcp_dependency_install=false",
        "features.tool_suggest=false",
        "features.unbounded_connection_retries=false",
        'web_search="disabled"',
        "plugins._default.enabled=false",
        'forced_login_method="chatgpt"',
        "skills.include_instructions=false",
        "project_doc_max_bytes=0",
    } <= set(argv)


@pytest.mark.parametrize("event_type", ["item.started", "item.completed"])
@pytest.mark.parametrize(
    "tool",
    [
        "command_execution",
        "mcp_tool_call",
        "web_search",
        "file_change",
        "image_generation",
        "apply_patch",
        "unknown_tool",
    ],
)
def test_tool_event_rejects_even_an_otherwise_valid_proposal(
    tmp_path, event_type, tool
):
    tool_event = {"type": event_type, "item": {"type": tool, "text": "private"}}
    cli = fake(tmp_path, [*EVENTS[:2], tool_event, *EVENTS[2:]])
    receipt = CodexAgent(executable=cli).propose(**REQUEST)
    assert receipt["status"] == "tool_use"
    assert receipt["response"] is None and receipt["response_text"] is None
    assert "private" not in json.dumps(receipt)


@pytest.mark.parametrize(
    ("events", "expected"),
    [
        (EVENTS[:-1], "invalid_events"),
        (EVENTS + EVENTS, "invalid_events"),
        (EVENTS + [{"type": "unknown"}], "invalid_events"),
        (EVENTS[:2] + EVENTS[3:4] + EVENTS[3:], "invalid_events"),
        ([{"type": "item.completed", "item": []}], "invalid_events"),
        ([{"type": "error", "message": "usage limit reached"}], "quota"),
        ([{"type": "turn.failed", "error": {"message": "not logged in"}}], "auth"),
        ([{"type": "error", "message": "private"}], "cli_error"),
        (
            EVENTS[:-1]
            + [{"type": "turn.completed", "usage": {"input_tokens": "oops"}}],
            "invalid_events",
        ),
        (
            EVENTS[:2]
            + [
                {
                    "type": "item.completed",
                    "item": {"type": "agent_message", "text": "private"},
                },
                EVENTS[-1],
            ],
            "invalid_response",
        ),
    ],
)
def test_reject_incomplete_damaged_or_failed_events(tmp_path, events, expected):
    cli = fake(tmp_path, events)
    receipt = CodexAgent(executable=cli).propose(**REQUEST)
    assert receipt["status"] == expected
    assert receipt["response"] is None and receipt["response_text"] is None
    assert "private" not in json.dumps(receipt)


def test_duplicate_keeps_no_candidate(tmp_path):
    receipt = CodexAgent(executable=fake(tmp_path)).propose(
        **REQUEST, seen=[["+", "demand", "cost"]]
    )
    assert receipt["status"] == "duplicate"
    assert receipt["response"] is None


@pytest.mark.parametrize(
    ("events", "tail", "expected"),
    [
        ([], 'print("bad JSON")', "invalid_events"),
        ([], 'print("x" * 400000)', "output_limit"),
        ([], 'print("quota: private", file=sys.stderr); sys.exit(1)', "quota"),
        ([], 'print("401 private", file=sys.stderr); sys.exit(1)', "auth"),
        ([], 'print("private", file=sys.stderr); sys.exit(1)', "cli_error"),
        (EVENTS, "sys.exit(1)", "cli_error"),
        (EVENTS, "time.sleep(30)", "timeout"),
        (
            EVENTS[:2] + [{"type": "item.started", "item": {"type": "web_search"}}],
            "time.sleep(30)",
            "tool_use",
        ),
        (
            [{"type": "error", "message": "Reconnecting... 1/5"}],
            "time.sleep(30)",
            "cli_error",
        ),
    ],
)
def test_bounded_execution_rejects_partial_output_and_never_retries(
    tmp_path, events, tail, expected
):
    cli = fake(tmp_path, events, tail=tail)
    receipt = CodexAgent(executable=cli, timeout=2).propose(**REQUEST)
    assert receipt["status"] == expected
    assert receipt["elapsed_ms"] < 5000
    assert receipt["response"] is None and receipt["response_text"] is None
    assert "private" not in json.dumps(receipt)
    assert len((tmp_path / "capture").read_text().splitlines()) == 1


def test_missing_cli_and_invalid_budget(tmp_path):
    agent = CodexAgent(executable=str(tmp_path / "missing"))
    assert agent.propose(**REQUEST)["status"] == "unavailable"
    for limit in (0, -1, True, 91, float("nan")):
        with pytest.raises(ValueError):
            CodexAgent(timeout=limit)


def test_cannot_repeat_recent_feedback_when_seen_omitted(tmp_path):
    context = {
        **REQUEST,
        "remaining": 3,
        "feedback": [{"id": "P01", "reason": "loss", "rule": ["+", "demand", "cost"]}],
    }
    receipt = CodexAgent(executable=fake(tmp_path)).propose(**context)
    assert receipt["status"] == "duplicate"
    assert receipt["response"] is None


@pytest.mark.parametrize(
    ("message", "expected"),
    [
        ("private warning about reroute", "cli_error"),
        ("usage limit reached", "quota"),
        ("Authentication required", "auth"),
    ],
)
def test_error_item_is_a_cli_failure_even_when_an_answer_follows(
    tmp_path, message, expected
):
    error = {"type": "item.completed", "item": {"type": "error", "message": message}}
    cli = fake(tmp_path, [*EVENTS[:2], error, *EVENTS[2:]])
    receipt = CodexAgent(executable=cli).propose(**REQUEST)
    assert receipt["status"] == expected
    assert receipt["response"] is None and receipt["response_text"] is None
    assert message not in json.dumps(receipt)
    assert len((tmp_path / "capture").read_text().splitlines()) == 1


# codex-cli 0.179.0 with the read-only flags, disconnected SSE fixture.
SKIP_DISCOVERY = (
    "Under-development features enabled: skip_host_skill_discovery. "
    "Under-development features are incomplete and may behave unpredictably. "
    "To suppress this warning, set `suppress_unstable_features_warning = true` "
    "in /private/fixture/config.toml."
)
HOST_DISABLED = (
    "Code Mode is unavailable because code-mode host is disabled. "
    "Code mode will fail closed; enable `features.code_mode_host` "
    "and install `codex-code-mode-host`."
)


def warning(message, index=0):
    return {
        "type": "item.completed",
        "item": {
            "id": f"item_{index}",
            "type": "error",
            "message": message,
            "severity": "warning",
        },
    }


@pytest.mark.parametrize("position", [0, 1])
def test_codex_startup_notices_leave_the_single_turn_intact(tmp_path, position):
    events = [
        *EVENTS[:position],
        warning(SKIP_DISCOVERY),
        warning(HOST_DISABLED, 1),
        *EVENTS[position:2],
        {
            "type": "item.completed",
            "item": {
                "type": "agent_message",
                "id": "item_2",
                "text": ANSWER,
                "phase": "final_answer",
            },
        },
        {"type": "turn.completed", "usage": {**USAGE, "cache_write_input_tokens": 0}},
    ]
    receipt = CodexAgent(executable=fake(tmp_path, events)).propose(**REQUEST)
    assert receipt["status"] == "ok"
    assert receipt["response_text"] == ANSWER
    assert receipt["usage"] == events[-1]["usage"]
    assert "private" not in json.dumps(receipt)
    assert len((tmp_path / "capture").read_text().splitlines()) == 1


def message(phase, text):
    return {
        "type": "item.completed",
        "item": {"type": "agent_message", "text": text, "phase": phase},
    }


def test_explicit_commentary_never_becomes_a_proposal(tmp_path):
    commentary = message("commentary", "private")
    final = message("final_answer", ANSWER)
    for middle, expected in (
        ([commentary, final], "ok"),
        ([message("commentary", ANSWER)], "invalid_events"),
        ([commentary, EVENTS[3]], "invalid_events"),
        ([message("private", ANSWER)], "invalid_events"),
        ([final, commentary], "invalid_events"),
        ([final, final], "invalid_events"),
        ([{**final, "type": "item.started"}, final], "invalid_events"),
        (
            [
                commentary,
                {"type": "item.updated", "item": {"type": "tool_call"}},
                final,
            ],
            "tool_use",
        ),
    ):
        events = [*EVENTS[:2], *middle, EVENTS[-1]]
        receipt = CodexAgent(executable=fake(tmp_path, events)).propose(**REQUEST)
        assert receipt["status"] == expected
        assert receipt["response_text"] == (ANSWER if expected == "ok" else None)
        assert "private" not in json.dumps(receipt)


@pytest.mark.parametrize(
    ("event", "status", "tag"),
    [
        (
            warning("usage limit reached private"),
            "quota",
            "item.completed/error/warning",
        ),
        (warning("401 private"), "auth", "item.completed/error/warning"),
        (
            warning("model rerouted private"),
            "cli_error",
            "item.completed/error/warning",
        ),
        (
            warning(HOST_DISABLED + " private"),
            "cli_error",
            "item.completed/error/warning",
        ),
        (
            {
                "type": "item.completed",
                "item": {"type": "error", "message": HOST_DISABLED},
            },
            "cli_error",
            "item.completed/error",
        ),
        (
            {"type": "item.started", "item": {"type": "private"}},
            "tool_use",
            "item.started/unknown",
        ),
        ({"type": "private"}, "invalid_events", "unknown"),
    ],
)
def test_startup_failures_report_only_allowlisted_diagnostics(
    tmp_path, event, status, tag
):
    events = [EVENTS[0], warning(SKIP_DISCOVERY), event, *EVENTS[1:]]
    result = CodexAgent(executable=fake(tmp_path, events)).propose(**REQUEST)
    assert result["status"] == status
    assert result["diagnostic"] == {"phase": "turn", "event": tag, "line": 3}
    assert "private" not in json.dumps(result)
    assert result["response_text"] is None
    assert len((tmp_path / "capture").read_text().splitlines()) == 1


@pytest.mark.parametrize(
    ("events", "tail", "phase", "tag", "status"),
    [
        (
            [{"type": "thread.started"}, *EVENTS[1:]],
            "",
            "thread",
            "thread.started",
            "invalid_events",
        ),
        (
            [*EVENTS[:2], warning(HOST_DISABLED), *EVENTS[2:]],
            "",
            "items",
            "item.completed/error/warning",
            "cli_error",
        ),
        (
            [
                *EVENTS[:2],
                {
                    "type": "item.started",
                    "item": {"type": "tool_call", "tool": "private"},
                },
            ],
            "",
            "items",
            "item.started/tool_call",
            "tool_use",
        ),
        (EVENTS[:2], 'print("private")', "items", "malformed", "invalid_events"),
        (
            EVENTS[:2],
            'print(\'{"type":"error","message":"quota private"}\',end=""); sys.exit(1)',
            "items",
            "error",
            "quota",
        ),
        (EVENTS[:2], "", "items", "turn.started", "invalid_events"),
    ],
)
def test_diagnostics_preserve_last_event_without_raw_text(
    tmp_path, events, tail, phase, tag, status
):
    result = CodexAgent(executable=fake(tmp_path, events, tail=tail)).propose(**REQUEST)
    assert result["status"] == status
    assert result["diagnostic"]["phase"] == phase
    assert result["diagnostic"]["event"] == tag
    assert "private" not in json.dumps(result)


@pytest.mark.parametrize(("stderr", "status"), [("quota", "quota"), ("401", "auth")])
def test_malformed_residual_cannot_hide_stderr_failure(tmp_path, stderr, status):
    tail = f'print("private", end=""); print("{stderr} private", file=sys.stderr); sys.exit(1)'
    result = CodexAgent(executable=fake(tmp_path, tail=tail)).propose(**REQUEST)
    assert result["status"] == status
    assert result["diagnostic"]["event"] == "malformed"
    assert result["response"] is result["response_text"] is None
    assert "private" not in json.dumps(result)


@pytest.mark.parametrize("index", range(6))
def test_contradictory_model_blocks_any_event_including_warning(tmp_path, index):
    events = [EVENTS[0], warning(HOST_DISABLED), *EVENTS[1:]]
    events[index] = {**events[index], "model": "gpt-other"}
    cli = fake(tmp_path, events)
    result = CodexAgent(executable=cli, model="gpt-6.2-sol").propose(**REQUEST)
    assert result["status"] == "cli_error"
    assert result["response"] is result["response_text"] is None
    assert len((tmp_path / "capture").read_text().splitlines()) == 1


@pytest.mark.parametrize("model", [None, "gpt-6.2-sol", "gpt-other"])
def test_nested_item_model_can_be_absent_but_cannot_override_request(tmp_path, model):
    events = [warning(HOST_DISABLED), *EVENTS]
    events = [
        {**e, "model": None, "item": {**e["item"], "model": model}}
        if "item" in e
        else {**e, "model": None}
        for e in events
    ]
    cli = fake(tmp_path, events)
    result = CodexAgent(executable=cli, model="gpt-6.2-sol").propose(**REQUEST)
    assert result["status"] == ("cli_error" if model == "gpt-other" else "ok")
    if model == "gpt-other":
        assert result["response"] is result["response_text"] is None
    else:
        assert result["model"] == model
