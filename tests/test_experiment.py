"""Run only on a disposable registered project with a one-test regression suite."""

import pytest

from algo_rsi.experiment import prepare, run
from vrptw.adapter import GOAL

pytest_plugins = ("test_delivery",)


def test_confirmation_locks_goal_source_budget_and_agent(repo):
    folder = repo.with_suffix(".evidence")
    draft = prepare(repo, GOAL, mode="codex")
    assert draft["requestedModel"] == "gpt-6.2-sol"
    assert draft["limit"] == 4
    draft = prepare(repo, GOAL)
    bad = prepare(repo, GOAL, check_depot=False)
    assert not bad["plan"]["valid"]
    for changed in (
        bad,
        prepare(repo, "尽量便宜"),
        dict(draft, limit=2),
        dict(draft, requestedModel="unexpected"),
        dict(draft, token=""),
        dict(draft, project={}),
    ):
        with pytest.raises(ValueError):
            run(repo, folder, changed, confirm=changed["token"])
    with pytest.raises(ValueError):
        run(repo, folder, draft, confirm="")
    assert not folder.exists()
    with pytest.raises(ValueError):
        prepare(repo, GOAL, limit=5)


def test_failure_counts_and_incomplete_run_never_reopens(repo):
    from algo_rsi.experiment import snapshot

    folder = repo.with_suffix(".evidence")
    draft = prepare(repo, GOAL, limit=2)
    state = run(repo, folder, draft, confirm=draft["token"])
    assert state == snapshot(folder)
    assert state["status"] == "rejected" and state["attempts"] == 2
    assert [event["verdict"] for event in state["events"][1::2]] == [
        "promoted",
        "invalid_response",
    ]
    assert not state["decision"]["holdout"] and not state["decision"]["frozen"]
    assert state["decision"]["reason"] == "insufficient_trials"
    with pytest.raises(FileExistsError):
        run(repo, folder, draft, confirm=draft["token"])


def test_two_patches_feedback_freeze_and_paired_reassessment(repo):
    import json

    folder = repo.with_suffix(".evidence")
    draft = prepare(repo, GOAL)
    state = run(repo, folder, draft, confirm=draft["token"])
    first, error, last = state["events"][1::2]
    assert first["trial"]["patch"] != last["trial"]["patch"]
    assert first["trial"]["evaluation"]["calls"] > 0
    assert last["trial"]["evaluation"]["calls"] > 0
    assert first["trial"]["sha"] == error["parent"] == last["parent"] == state["best"]
    assert json.loads(last["receipt"]["prompt"].splitlines()[-1])["feedback"] == [
        first["feedbackOut"],
        {"id": "P02", "error": "invalid_response"},
    ]
    assert state["freeze"]["at"] >= last["at"]
    decision = state["decision"]
    assert decision["eligible"] and decision["frozen"] == state["best"]
    assert decision["patch"] == first["trial"]["patch"]
    pairs = decision["holdout"]
    assert pairs["wins"] + pairs["losses"] + pairs["ties"] == 12
    assert pairs["baseline"]["vehicles"] == pairs["candidate"]["vehicles"] + 1


def test_cli_codex_plan_never_calls_model(repo, monkeypatch, capsys):
    import json

    from algo_rsi.cli import main

    monkeypatch.chdir(repo)
    assert main(["plan", "--mode", "codex"]) == 0
    draft = json.loads(capsys.readouterr().out)
    assert draft["requestedModel"] == "gpt-6.2-sol"
    assert draft["token"] == prepare(repo, GOAL, mode="codex")["token"]

    assert (
        main(["plan", "--mode", "codex", "--policy", "attempts", "--limit", "50"]) == 0
    )
    draft = json.loads(capsys.readouterr().out)
    assert draft["policy"] == "attempts" and draft["limit"] == 50


def test_attempt_policy_and_integer_limit_are_confirmed(repo):
    folder = repo.with_suffix(".evidence")
    legacy = prepare(repo, GOAL, mode="codex", limit=4)
    explicit = prepare(repo, GOAL, mode="codex", limit=4, policy="attempts")
    assert "policy" not in legacy
    assert explicit["token"] != legacy["token"]
    for plan, confirmation in (
        (legacy, explicit["token"]),
        (explicit, legacy["token"]),
        (dict(explicit, limit=5), explicit["token"]),
        (dict(explicit, policy=None), explicit["token"]),
    ):
        with pytest.raises(ValueError, match="confirmation_required"):
            run(repo, folder, plan, confirm=confirmation)
    for limit in (0, True, 1.5, "2", 51):
        with pytest.raises(ValueError, match="invalid_plan"):
            prepare(repo, GOAL, mode="codex", limit=limit, policy="attempts")
    for policy in ("unknown", "attempts"):
        with pytest.raises(ValueError, match="invalid_plan"):
            prepare(repo, GOAL, mode="fixture", policy=policy)
    assert not folder.exists()


class StubCodex:
    """Produce offline protocol receipts while retaining the real trial path."""

    def __init__(self, *, model, rules, blocked=None):
        self.model = model
        self.rules = rules
        self.blocked = blocked

    def propose(self, *, seen, **request):
        from tools.engine_check import FixedAgent

        result = FixedAgent(self.rules, len(self.rules)).propose(seen=seen, **request)
        if request["remaining"] == self.blocked:
            result["status"] = "quota"
        return dict(result, model=self.model, requested_model=self.model)


@pytest.mark.parametrize(("blocked", "attempts"), [(None, 8), (5, 4)])
def test_attempt_policy_uses_real_engine_and_replays(
    repo, monkeypatch, blocked, attempts
):
    import json
    from functools import partial

    from algo_rsi.experiment import verify
    from algo_rsi.experiment.records import digest, encode, save
    from tools.engine_check import WINNER

    rules = (WINNER, "demand", "cost", None, None, None, None, None)
    monkeypatch.setattr(
        "algo_rsi.experiment.lifecycle.CodexAgent",
        partial(StubCodex, rules=rules, blocked=blocked),
    )
    folder = repo.with_suffix(".evidence")
    draft = prepare(repo, GOAL, mode="codex", limit=len(rules), policy="attempts")
    state = run(repo, folder, draft, confirm=draft["token"])
    assert state["attempts"] == attempts
    assert [event["id"] for event in state["events"][::2]] == [
        f"P{i:02d}" for i in range(1, attempts + 1)
    ]
    assert sum(bool(event["trial"]) for event in state["events"][1::2]) == 3
    assert verify(repo, folder) == state
    if blocked:
        assert state["decision"]["reason"] == "quota"
        assert state["freeze"] is None and state["decision"]["holdout"] is None
    else:
        assert state["freeze"]["at"] >= state["events"][-1]["at"]
        assert state["decision"]["holdout"] is not None
        prompt = json.loads(state["events"][-1]["receipt"]["prompt"].splitlines()[-1])
        assert prompt["remaining"] == 1
        assert [row["id"] for row in prompt["feedback"]] == ["P03", "P06", "P07"]

        short_log = state["events"][:-2]
        save(folder / "events.jsonl", b"".join(encode(e) + b"\n" for e in short_log))
        decision = dict(state["decision"], eventsDigest=digest(short_log))
        save(folder / "decision.json", decision)
        save(folder / "decision.sha256", digest(decision).encode())
        with pytest.raises(ValueError, match="evidence_mismatch: budget"):
            verify(repo, folder)


def test_single_attempt_cannot_open_holdout(repo, monkeypatch):
    from functools import partial

    from algo_rsi.experiment import verify
    from tools.engine_check import WINNER

    monkeypatch.setattr(
        "algo_rsi.experiment.lifecycle.CodexAgent", partial(StubCodex, rules=(WINNER,))
    )
    folder = repo.with_suffix(".evidence")
    draft = prepare(repo, GOAL, mode="codex", limit=1, policy="attempts")
    state = run(repo, folder, draft, confirm=draft["token"])
    assert state["attempts"] == 1
    assert state["best"] != draft["project"]["sha"]
    assert state["decision"]["reason"] == "insufficient_trials"
    assert state["freeze"] is None and state["decision"]["holdout"] is None
    assert verify(repo, folder) == state


def test_no_winner_does_not_reveal_holdout_even_after_two_scores(repo, monkeypatch):
    from functools import partial

    from algo_rsi.experiment import verify
    from algo_rsi.rules import BASELINE_RULE
    from tools.engine_check import FixedAgent

    # External proposal fixture only. Run the real engine, Git, regression, solver and judge.
    monkeypatch.setattr(
        "algo_rsi.experiment.lifecycle.FixedAgent",
        partial(FixedAgent, rules=("demand", "demand", ["+", BASELINE_RULE, 0])),
    )
    folder = repo.with_suffix(".evidence")
    draft = prepare(repo, GOAL)
    state = run(repo, folder, draft, confirm=draft["token"])
    assert state["best"] == draft["project"]["sha"]
    assert [e["verdict"] for e in state["events"][1::2]] == [
        "rejected",
        "duplicate",
        "tie",
    ]
    assert state["decision"]["reason"] == "no_winner"
    assert state["freeze"] is None and state["decision"]["holdout"] is None
    assert verify(repo, folder) == state


def test_next_suggestion_and_stop_take_effect_before_next_grant(repo):
    import time
    from concurrent.futures import ThreadPoolExecutor

    from algo_rsi.experiment import snapshot, stop, suggest, verify

    folder = repo.with_suffix(".evidence")
    draft = prepare(repo, GOAL)
    with ThreadPoolExecutor(max_workers=1) as executor:
        future = executor.submit(run, repo, folder, draft, confirm=draft["token"])
        deadline = time.monotonic() + 20
        while (
            not (folder / "experiment.json").exists()
            and not future.done()
            and time.monotonic() < deadline
        ):
            time.sleep(0.01)
        with pytest.raises(ValueError, match="invalid_suggestion"):
            suggest(folder, "改评测预算")
        suggest(folder, "考虑大需求客户。")
        while (
            not snapshot(folder)["events"]
            and not future.done()
            and time.monotonic() < deadline
        ):
            time.sleep(0.01)
        assert snapshot(folder)["status"] == "running"
        import shutil

        copied = folder.with_suffix(".interrupted")
        shutil.copytree(folder, copied)
        assert snapshot(copied)["status"] == "interrupted"
        assert snapshot(copied)["attempts"] == 1
        stop(folder)
        state = future.result(timeout=20)
    assert state["status"] == "stopped" and state["attempts"] == 1
    assert state["events"][1]["suggestion"] == "考虑大需求客户。"
    assert verify(repo, folder) == state
    with pytest.raises(ValueError, match="not_running"):
        suggest(folder, "考虑大需求客户。")


@pytest.mark.parametrize(
    ("failure", "reason"),
    [
        ("extra", "vehicle_regression"),
        ("tie", "no_holdout_gain"),
        ("invalid", "infeasible"),
        ("tests", "regression_failed"),
    ],
)
def test_each_holdout_gate_can_veto_an_otherwise_eligible_patch(failure, reason):
    from copy import deepcopy

    from algo_rsi.experiment.decision import assess

    seeds = list(range(1, 13))
    before = {
        "valid": True,
        "vehicles": 48,
        "distance": 120,
        "cases": [
            {
                "id": f"case-{s}",
                "instance": {"seed": s},
                "seed": s,
                "solverSeed": s + 111,
                "valid": True,
                "vehicles": 4,
                "distance": 10,
            }
            for s in seeds
        ],
    }
    after = deepcopy(before)
    if failure != "tie":
        after["cases"][0]["vehicles"] = 2
        after["vehicles"] -= 2
    if failure == "extra":
        after["cases"][1]["vehicles"] = 5
        after["vehicles"] += 1
    if failure == "invalid":
        after["cases"][1]["valid"] = False
        after["valid"] = False
    result = assess(before, after, seeds, {"exit": int(failure == "tests")})
    assert result["status"] == "rejected" and result["reason"] == reason


class ToolAttempt:
    """A fixed process error. Never return any candidate or raw tool output."""

    def __init__(self, *, limit):
        self.limit = limit

    def propose(self, *, seen, **request):
        from tools.engine_check import FixedAgent

        receipt = FixedAgent((None,) * 4, self.limit).propose(seen=seen, **request)
        return dict(receipt, status="tool_use")


def test_tool_attempt_blocks_further_grants(repo, monkeypatch):
    from algo_rsi.experiment import verify

    monkeypatch.setattr("algo_rsi.experiment.lifecycle.FixedAgent", ToolAttempt)
    folder = repo.with_suffix(".evidence")
    draft = prepare(repo, GOAL)
    state = run(repo, folder, draft, confirm=draft["token"])
    assert state["status"] == "blocked" and state["attempts"] == 1
    assert state["decision"]["reason"] == "tool_use"
    assert verify(repo, folder) == state


def test_plan_rejects_clean_but_changed_registered_priority(repo):
    from test_delivery import git

    from algo_rsi.rules import render_rule
    from vrptw.project import TARGET

    (repo / TARGET).write_text(render_rule("cost"))
    git(repo, "commit", "-qam", "change the registered baseline")
    assert not git(repo, "status", "--porcelain")
    with pytest.raises(ValueError, match="source_drift"):
        prepare(repo, GOAL)
