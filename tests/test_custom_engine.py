"""Exercise real OpenEvolve steps and the Codex protocol with a local CLI double."""

import hashlib
import json
import sys
from functools import partial
from threading import Event

import pytest

from algo_rsi.agent import CodexAgent, routing
from algo_rsi.custom import audit, engine, runtime
from algo_rsi.custom import workspace as custom
from algo_rsi.custom.strategy import PRESETS
from algo_rsi.limits import MAX_SOURCE_BYTES
from algo_rsi.server import Problem, Workspace


def solve(expression):
    return f"def solve(case):\n    return {expression}\n"


BASE = solve("case['x']")
LOWER = solve("case['x'] - 1")
HIGHER = solve("case['x'] + 1")
TIE = solve("-case['x']")
INVALID = solve("None")
EVALUATOR = "def evaluate(case, result):\n    if result == None:\n        return None\n    return abs(result)\n"
CASES = [{"x": 3, "hidden": "private-example"}, {"x": 5, "hidden": "never-send"}]


@pytest.fixture
def mock_cli(tmp_path, monkeypatch):
    executable = tmp_path / "test-codex"
    executable.write_text(f"""#!{sys.executable} -S
import json, pathlib, sys
folder = pathlib.Path(__file__).parent
prompt = sys.stdin.read()
model = sys.argv[sys.argv.index('--model') + 1]
with (folder / 'models').open('a') as stream:
    print(model, file=stream)
with (folder / 'calls').open('a') as stream:
    print(json.dumps(prompt), file=stream)
attempt = json.loads(prompt.splitlines()[-1])['id']
source = (folder / attempt).read_text()
if source == 'quota':
    print(json.dumps(dict(type='error', message='usage limit')))
else:
    text = json.dumps(dict(source=source, hypothesis='尝试另一种选择。'))
    print(json.dumps(dict(type='thread.started', thread_id='test', model=model)))
    print(json.dumps(dict(type='turn.started')))
    print(json.dumps(dict(type='item.completed', item=dict(type='agent_message',text=text))))
    print(json.dumps(dict(type='turn.completed', usage=dict(output_tokens=12))))
""")
    executable.chmod(0o700)
    monkeypatch.setattr(
        engine, "CodexAgent", partial(CodexAgent, executable=str(executable))
    )

    def write_sources(sources):
        for i, source in enumerate(sources, 1):
            (tmp_path / f"P{i:02d}").write_text(source)

    return write_sources


@pytest.fixture
def run(mock_cli, tmp_path):
    def experiment(*sources, **options):
        mock_cli(sources)
        events = []
        settings = {
            "description": "测试求解器",
            "goal": "优化绝对值总和",
            "direction": "min",
            "algorithm": BASE,
            "evaluator": EVALUATOR,
            "cases": CASES,
            "baseline": runtime.evaluate(BASE, EVALUATOR, CASES),
            "limit": 4,
            "emit": events.append,
            "stop": lambda: False,
        }
        best = engine.evolve(**(settings | options))
        assert [row["phase"] for row in events] == ["started", "finished"] * len(
            sources
        )
        calls = tmp_path / "calls"
        prompts = (
            [json.loads(line) for line in calls.read_text().splitlines()]
            if calls.exists()
            else []
        )
        assert len(prompts) == len(sources)
        for event, prompt in zip(events[1::2], prompts, strict=True):
            assert event["receipt"]["prompt"] == prompt
            assert (
                event["receipt"]["prompt_sha256"]
                == hashlib.sha256(prompt.encode()).hexdigest()
            )
            assert all(
                word not in prompt
                for word in (
                    str(tmp_path),
                    "private-example",
                    "never-send",
                    EVALUATOR.splitlines()[0],
                )
            )
        return best, events[1::2]

    return experiment


@pytest.mark.parametrize(
    "direction, winner, score", [("min", LOWER, 6), ("max", HIGHER, 10)]
)
def test_evolve_rescores_same_data_and_feeds_back_the_selected_code(
    run, direction, winner, score
):
    best, (first, second) = run(winner, TIE, direction=direction)
    assert first["verdict"] == "promoted"
    assert first["evaluation"]["score"] == score
    assert first["receipt"]["usage"] == {"output_tokens": 12}
    assert first["receipt"]["requested_model"] == first["requestedModel"]
    assert first["receipt"]["response"]["source"] == winner
    assert second["parent"] == second["best"] == first["id"] == "P01"
    assert second["verdict"] == "rejected"
    assert second["evaluation"]["score"] == 8
    prompt = second["receipt"]["prompt"]
    context = json.loads(prompt.splitlines()[-1])
    assert context["source"] == best == winner
    assert context["feedback"] == second["feedback"]
    assert context["feedback"][0]["score"] == score
    assert context["feedback"][0]["parent_score"] == 8
    assert (
        context["description"] == "测试求解器" and context["goal"] == "优化绝对值总和"
    )
    assert runtime.LEGACY_RULES in prompt


def test_invalid_and_duplicate_spend_grants_but_do_not_count_as_valid_or_replace_parent(
    run,
):
    best, events = run(BASE + "# whitespace and comment\n", INVALID, HIGHER, TIE)
    assert [row["verdict"] for row in events] == [
        "duplicate",
        "invalid_candidate",
        "rejected",
        "tie",
    ]
    assert best == BASE
    assert all(row["best"] == row["parent"] == "P00" for row in events)


def test_quota_stops_after_invalid_code_without_fallback(run):
    best, events = run("import os\n" + BASE, "quota")
    assert [row["verdict"] for row in events] == ["invalid_response", "quota"]
    assert all(row["source"] is None and row["evaluation"] is None for row in events)
    assert best == BASE


def test_bounded_attempt_count(run):
    best, events = run(LOWER, limit=1)
    assert best == LOWER and len(events) == 1


def test_attempt_policy_stops_after_blocking_error_even_with_larger_budget(run):
    _, events = run(LOWER, TIE, "quota", limit=8, policy=engine.ATTEMPTS_POLICY)
    assert [event["verdict"] for event in events] == ["promoted", "rejected", "quota"]


def test_full_length_candidate_and_prompt_survive_nested_cli_json(run):
    padded = LOWER + "#"
    padded += "\\" * (MAX_SOURCE_BYTES - len(padded.encode()))
    best, (first, second) = run(padded, TIE, limit=2, policy=engine.ATTEMPTS_POLICY)
    assert best == first["source"] == padded
    assert json.loads(second["receipt"]["prompt"].splitlines()[-1])["source"] == padded
    assert "at most 65536 bytes" in second["receipt"]["prompt"]
    event = {
        "type": "item.completed",
        "item": {"type": "agent_message", "text": first["receipt"]["response_text"]},
    }
    assert len(json.dumps(event).encode()) > 256 * 1024


@pytest.mark.parametrize("policy", ["attempts", "search"])
def test_five_real_controller_steps_and_verified_attempt_budget(
    tmp_path, mock_cli, policy, monkeypatch
):
    monkeypatch.setattr(routing, "randbits", lambda _: 4)
    monkeypatch.delenv(routing.ENV, raising=False)
    if policy == "attempts":
        monkeypatch.setenv(routing.ENV, "gpt-6.2-astra")
    mock_cli([LOWER, TIE, HIGHER, solve("case['x'] + 2"), solve("case['x'] + 3")])
    app = Workspace(tmp_path / "repo", tmp_path / "records", None)
    inputs = {
        "description": "Test an uploaded algorithm",
        "goal": "Minimize absolute output",
        "algorithm": BASE,
        "evaluator": EVALUATOR,
        "direction": "min",
        "limit": 5,
        "policy": policy,
        "format": "json",
        "text": json.dumps(CASES),
        "testFormat": "csv",
        "testText": "x\n7\n",
    }
    if policy == "search":
        inputs["strategy"] = dict(
            PRESETS["standard"],
            islands=2,
            archive=3,
            exploration=0,
            exploitation=100,
            weighted=0,
            migrationInterval=2,
        )
    plan = app.write("/api/custom/plan", inputs)
    payload = {"ticket": plan["ticket"], "confirm": plan["token"], "consent": True}
    for extra in ({}, {"confirmLimit": 4}, {"confirmLimit": 5.0}):
        with pytest.raises(Problem):
            app.write("/api/custom/start", payload | extra)
    monkeypatch.setenv(
        routing.ENV, "invalid"
    )  # Neither start nor replay reads a new policy.
    payload["confirmLimit"] = 5
    run = app.write("/api/custom/start", payload)
    app.uploads.worker.join(timeout=20)
    folder = app.uploads.root / run["id"]
    record = audit.load(folder)
    assert record["status"] == "completed"
    finished = record["events"][1::2]
    assert [event["id"] for event in finished] == [f"P{i:02d}" for i in range(1, 6)]
    assert all(event["evaluation"]["valid"] for event in finished)
    assert record["frozen"] == record["selected"] == "P01"
    assert (folder / "selected.py").read_text() == LOWER
    assert audit.verify(folder) == {"verified": True}
    expected = (
        ["gpt-6.2-sol"] + ["gpt-6.1-terra"] * 4
        if policy == "search"
        else ["gpt-6.2-astra"] * 5
    )
    assert (tmp_path / "models").read_text().splitlines() == expected
    assert [r["requestedModel"] for r in record["events"][::2]] == expected
    assert [r["requestedModel"] for r in finished] == expected
    assert [r["receipt"]["model"] for r in finished] == expected
    assert [r["receipt"]["requested_model"] for r in finished] == expected
    assert record["confirmedLimit"] == 5
    audit.save(folder, record | {"modelPolicy": record["modelPolicy"] | {"seed": 6}})
    with pytest.raises(ValueError):
        audit.verify(folder)
    changed = [row.copy() for row in record["events"]]
    changed[0]["requestedModel"] = "gpt-other"
    audit.save(folder, record | {"events": changed})
    with pytest.raises(ValueError):
        audit.verify(folder)
    changed = [row.copy() for row in record["events"]]
    for edit in ({"requested_model": "gpt-other"}, {"usage": {"output_tokens": -1}}):
        changed[1]["receipt"] = finished[0]["receipt"] | edit
        audit.save(folder, record | {"events": changed})
        with pytest.raises(ValueError):
            audit.verify(folder)
    audit.save(folder, record | {"confirmedLimit": 4})
    with pytest.raises(ValueError):
        audit.verify(folder)

    if policy == "search":
        assert record["stopReason"] == "calls"
        assert [event["island"] for event in finished] == [1, 2, 1, 2, 1]
        assert finished[1]["parent"] == "P00" and finished[-1]["parent"] != "P00"
        assert record["elites"][0] == "P01"
        for edits in (
            {"stopReason": "manual"},
            {"elites": ["P00"]},
            {"elapsed": -1},
        ):
            audit.save(folder, record | edits)
            with pytest.raises(ValueError):
                audit.verify(folder)
        modified = [event.copy() for event in record["events"]]
        assert all(type(e["migrant"]) is bool for e in finished)
        assert finished[1]["fromIsland"] == 1 and not finished[1]["migrant"]
        modified[-1]["migrant"] = not finished[-1]["migrant"]
        audit.save(folder, record | {"events": modified})
        with pytest.raises(ValueError):
            audit.verify(folder)
        modified = [event.copy() for event in record["events"]]
        modified[2]["island"] = 1
        audit.save(folder, record | {"events": modified})
        with pytest.raises(ValueError):
            audit.verify(folder)

    shortened = record | {"events": record["events"][:-2]}
    audit.save(folder, shortened)
    with pytest.raises(ValueError):
        audit.verify(folder)

    record["inputs"]["policy"] = "changed"
    audit.save(folder, record)
    with pytest.raises(ValueError):
        audit.verify(folder)


@pytest.mark.parametrize("case", ["manual", "quota", "late", "git_error", "save_error"])
def test_final_attempt_and_local_failure_are_recorded_consistently(
    tmp_path, mock_cli, monkeypatch, case
):
    mock_cli([LOWER, "quota" if case == "quota" else TIE])
    entered, resume = Event(), Event()

    def pause():
        entered.set()
        assert resume.wait(timeout=10)

    if case in ("manual", "quota"):

        def evolve(**kwargs):
            emit = kwargs["emit"]

            def emit_and_pause(event):
                emit(event)
                if event["id"] == "P02" and event["phase"] == "started":
                    pause()

            return engine.evolve(**(kwargs | {"emit": emit_and_pause}))

        monkeypatch.setattr(custom, "evolve", evolve)
    if case == "late":

        def report(inputs, source):
            pause()
            return audit.report(inputs, source)

        monkeypatch.setattr(custom, "report", report)
    if case == "git_error":

        def commit(folder, label, source, parent=None):
            if label == "P02":
                raise OSError("test local write failure")
            return audit.commit(folder, label, source, parent)

        monkeypatch.setattr(custom, "commit", commit)
    if case == "save_error":

        def save(folder, record):
            if record["status"] == "completed":
                raise OSError("test terminal record write failure")
            return audit.save(folder, record)

        monkeypatch.setattr(custom, "save", save)

    app = Workspace(tmp_path / "repo", tmp_path / "records", None)
    plan = app.write(
        "/api/custom/plan",
        dict(
            custom.samples()["sample"],
            policy="search",
            strategy=dict(PRESETS["quick"], iterations=2),
            algorithm=BASE,
            evaluator=EVALUATOR,
            format="json",
            text=json.dumps(CASES),
            testText="x\n7\n",
        ),
    )
    run = app.write(
        "/api/custom/start",
        {"ticket": plan["ticket"], "confirm": plan["token"], "consent": True},
    )
    try:
        if case == "late":
            assert entered.wait(timeout=10)
            with pytest.raises(Problem):
                app.write("/api/custom/stop", run)
        elif case in ("manual", "quota"):
            assert entered.wait(timeout=10)
            assert app.write("/api/custom/stop", run) == {"ok": True}
    finally:
        resume.set()
        app.uploads.worker.join(timeout=20)
    folder = app.uploads.root / run["id"]
    record = audit.load(folder)
    expected = {
        "manual": ("stopped", "manual", "P00"),
        "quota": ("blocked", "quota", "P00"),
        "late": ("completed", "iterations", "P01"),
        "git_error": ("interrupted", "engine_error", "P00"),
        "save_error": ("interrupted", "engine_error", "P00"),
    }[case]
    assert (record["status"], record["stopReason"], record["selected"]) == expected
    assert record["events"][-1]["receipt"]
    assert app.uploads.active is None
    assert (folder / "selected.py").read_text() == (LOWER if case == "late" else BASE)
    if case in ("manual", "quota"):
        assert record["stopRequestedAt"] <= record["decisionAt"]
        assert record["generalization"]["reason"] == "sealed"
    if case in ("git_error", "save_error"):
        with pytest.raises(Problem, match="实验中断"):
            app.write("/api/custom/verify", run)
    else:
        assert app.write("/api/custom/verify", run) == {"verified": True}
    if case == "manual":
        # A stop already accepted between attempts cannot admit P02.
        audit.save(folder, record | {"stopRequestedAt": record["events"][1]["at"]})
        with pytest.raises(ValueError):
            audit.verify(folder)


def test_stop_before_first_grant(run):
    assert run(stop=lambda: True) == (BASE, [])


@pytest.mark.parametrize(
    "invalid",
    [
        {"limit": 5},
        {"limit": 51, "policy": engine.ATTEMPTS_POLICY},
        {"limit": 1.0, "policy": engine.ATTEMPTS_POLICY},
        {"policy": "unknown"},
        {"limit": True},
        {"direction": "other"},
        {"baseline": {"valid": False}},
    ],
)
def test_invalid_plan_stops_before_first_call(run, invalid):
    with pytest.raises(ValueError, match="invalid_plan"):
        run(**invalid)


def test_runtime_failure_does_not_count_as_evaluation_and_tie_keeps_original_parent(
    run,
):
    broken = solve("case['missing']")
    best, (failed, tie, win) = run(broken, TIE, LOWER)
    assert failed["source"] == broken
    assert failed["evaluation"] is None
    assert failed["verdict"] == "invalid_candidate"
    assert tie["verdict"] == "tie"
    assert win["parent"] == "P00" and win["best"] == "P03"
    assert best == LOWER


def test_fixed_negative_scores_and_no_extra_call_after_stop(run):
    evaluator = "def evaluate(case, result):\n    return -result\n"
    flags = iter([False, True])
    best, (event,) = run(
        HIGHER,
        evaluator=evaluator,
        baseline=runtime.evaluate(BASE, evaluator, CASES),
        stop=lambda: next(flags),
    )
    assert event["evaluation"]["scores"] == [-4, -6]
    assert best == HIGHER


@pytest.mark.parametrize(
    "source",
    [
        "def solve(case):\n    'docstring only'\n    return case['x']",
        "# This comment does not change solve()\n" + BASE,
        "def solve(case): return (case['x'])",
    ],
)
def test_cosmetic_rewrites_do_not_count_as_new_algorithms(source):
    raw = json.dumps({"hypothesis": "无变化。", "source": source})
    with pytest.raises(ValueError, match="duplicate"):
        engine.decode_proposal(raw, seen=[BASE])


def test_guarded_search_skips_invalid_candidate_and_verifies_same_checks(
    mock_cli, tmp_path
):
    mock_cli([solve("9"), solve("case['hi']")])
    app = Workspace(tmp_path / "repo", tmp_path / "out", None)
    inputs = custom.samples()["sample"] | {
        "policy": "search",
        "strategy": PRESETS["quick"],
    }
    plan = app.write("/api/custom/plan", inputs)
    run = app.write(
        "/api/custom/start",
        {
            "ticket": plan["ticket"],
            "confirm": plan["token"],
            "consent": True,
        },
    )
    app.uploads.worker.join(timeout=15)
    folder = app.uploads.root / run["id"]
    record = custom.load(folder)
    finished = [e for e in record["events"] if e["phase"] == "finished"]
    assert finished[0]["verdict"] == "invalid_candidate"
    proof = finished[0]["evaluation"]["artifacts"]["feasibility"]
    assert proof["status"] == "failed" and "上下界" in proof["rows"][2]["reason"]
    assert "P01" not in record["elites"] and record["best"] != "P01"
    assert finished[1]["evaluation"]["artifacts"]["feasibility"]["status"] == "passed"
    assert app.write("/api/custom/verify", run) == {"verified": True}
    record["preflight"]["feasibility"]["rows"][0]["passed"] = False
    custom.save(folder, record)
    with pytest.raises(ValueError):
        custom.verify(folder)
