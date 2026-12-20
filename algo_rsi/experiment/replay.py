"""Rebuild prompts and all scores without access to an agent or trial commits."""

import re
import tempfile
from hashlib import sha256
from itertools import batched
from pathlib import Path

from algo_rsi.agent import build_prompt, decode_proposal
from algo_rsi.agent.protocol import with_failure
from algo_rsi.delivery.replay import patch, reproduce, restore
from algo_rsi.engine import BLOCKING_ERRORS
from algo_rsi.problems import resolve
from algo_rsi.rules import render_rule

from .decision import freeze
from .records import definition, digest, snapshot


def _same(actual: object, expected: object, context: str) -> None:
    if digest(actual) != digest(expected):
        raise ValueError("evidence_mismatch: " + context)


def _development(path: Path, folder: Path, state: dict) -> dict | None:
    exp = state["experiment"]
    problem = resolve(exp["plan"]["scenario"])
    adapter = problem.adapter
    best = exp["project"]["sha"]
    seeds = exp["plan"]["developmentSeeds"]
    dataset = exp.get("dataset")
    previous = reproduce(problem, path, adapter.BASELINE_RULE, seeds, dataset=dataset)
    _same(state["baseline"], previous, "baseline")
    seen, feedback, rule, winner = (
        [adapter.BASELINE_RULE],
        [],
        adapter.BASELINE_RULE,
        None,
    )
    if (
        state["attempts"] > exp["limit"]
        or len(state["events"]) != state["attempts"] * 2
    ):
        raise ValueError("invalid_budget")
    for i, (started, event) in enumerate(batched(state["events"], 2), 1):
        if exp.get("policy") is None and len(seen) >= 3:
            raise ValueError("extra_attempt")
        aid = f"P{i:02d}"
        request = {
            "parent": best,
            "incumbent": best,
            "remaining": exp["limit"] + 1 - i,
            "feedback": feedback,
            "suggestion": started["suggestion"],
        }
        for offset, item in enumerate((started, event)):
            expected = dict(
                request,
                id=aid,
                runId=exp["runId"],
                phase=("started", "finished")[offset],
                seq=2 * i - 1 + offset,
            )
            _same({key: item[key] for key in expected}, expected, "attempt")
        receipt = event["receipt"]
        prompt = build_prompt(**request, parent_rule=rule, scenario=problem.id)
        _same(receipt["prompt"], prompt, "prompt")
        _same(
            receipt["prompt_sha256"],
            sha256(prompt.encode()).hexdigest(),
            "prompt_digest",
        )
        _same(receipt["requested_model"], exp["requestedModel"], "requested_model")
        if (exp["mode"] == "fixture") != (receipt["model"] == "fixture"):
            raise ValueError("unexpected_agent")
        trial = event["trial"]
        verdict = receipt["status"]
        if verdict in BLOCKING_ERRORS and i != state["attempts"]:
            raise ValueError("extra_attempt")
        if verdict != "ok":
            _same(
                [trial, receipt["response"], receipt["response_text"]],
                [None] * 3,
                "failed_attempt",
            )
            feedback = with_failure(feedback, aid, verdict)
            _same(event["feedbackOut"], feedback[-1], "failure")
        else:
            response = decode_proposal(
                receipt["response_text"], seen=seen, scenario=problem.id
            )
            _same(receipt["response"], response, "proposal")
            child = response["rule"]
            seen.append(child)
            if not re.fullmatch("[a-f0-9]{40}", trial["sha"]) or trial["sha"] == best:
                raise ValueError("invalid_trial")
            source = render_rule(child, scenario=problem.id)
            _same(trial["source"], source, "source")
            _same(trial["sha256"], sha256(source.encode()).hexdigest(), "source_digest")
            _same(trial["regression"]["exit"], 0, "regression")
            for key, old in (("diff", rule), ("patch", adapter.BASELINE_RULE)):
                expected = patch(problem, path, old, child)
                _same(trial[key], expected, key)
                _same(
                    (folder / "candidates" / aid / key).read_bytes().decode(),
                    expected,
                    key,
                )
            result = reproduce(problem, path, child, seeds, dataset=dataset)
            _same(trial["evaluation"], result, "development")
            feedback = [adapter.feedback_for(aid, child, previous, result)]
            _same(event["feedbackOut"], feedback[0], "feedback")
            _same(
                event["firstChange"],
                adapter.first_change(previous, result),
                "first_change",
            )
            delta = adapter.compare(result, previous)
            verdict = {-1: "promoted", 0: "tie", 1: "rejected"}[delta]
            if delta < 0:
                previous, rule, best, winner = result, child, trial["sha"], event
        _same([event["best"], event["verdict"]], [best, verdict], "selection")
    return winner


def _verify(root: Path, folder: Path, path: Path) -> dict:
    state = snapshot(folder)
    exp, decision = state["experiment"], state["decision"]
    if (
        not decision
        or state["status"] == "blocked"
        and decision["reason"] == "execution_failed"
    ):
        raise ValueError("incomplete_record")
    _same((folder / "decision.sha256").read_text(), digest(decision), "decision")
    base = exp["project"]["sha"]
    problem = resolve(exp["plan"]["scenario"])
    adapter = problem.adapter
    draft = definition(
        restore(problem, root, path, base),
        exp["plan"]["goal"],
        exp["mode"],
        exp["limit"],
        True,
        scenario=problem.id,
        description=exp.get("description", ""),
        dataset=exp.get("dataset"),
        policy=exp.get("policy"),
    )
    if not draft["plan"]["valid"] or ("policy" in exp) != ("policy" in draft):
        raise ValueError("invalid_plan")
    _same({k: exp[k] for k in draft}, draft, "plan")
    _same(decision["base"], base, "base")
    for key, value in (
        ("experiment", exp),
        ("events", state["events"]),
        ("baseline", state["baseline"]),
    ):
        _same(decision[key + "Digest"], digest(value), key)
    winner = _development(path, folder, state)
    success = sum(bool(e.get("trial")) for e in state["events"])
    events = state["events"]
    last = events[-1]["verdict"] if events else None
    status, reason = "rejected", None
    if state["status"] == "stopped":
        status, reason = "stopped", "user_stop"
    elif last in BLOCKING_ERRORS:
        status, reason = "blocked", last
    else:
        if exp.get("policy") == "attempts" or success < 2:
            _same(state["attempts"], exp["limit"], "budget")
        if success < 2:
            reason = "insufficient_trials"
        elif not winner:
            reason = "no_winner"
    if reason:
        _same(
            [
                state["freeze"],
                decision["holdout"],
                decision["frozen"],
                decision["patch"],
                decision["patchSha256"],
            ],
            [None] * 5,
            "sealed_holdout",
        )
    else:
        frozen = state["freeze"]
        _same(frozen, freeze(base, winner, frozen["at"]), "freeze")
        if not events[-1]["at"] <= frozen["at"] <= decision["completedAt"]:
            raise ValueError("invalid_freeze_time")
        trial = winner["trial"]
        _same(decision["patch"], trial["patch"], "patch")
        _same(
            (folder / "final.patch").read_bytes().decode(),
            trial["patch"],
            "final_patch",
        )
        for key in ("frozen", "patchSha256"):
            _same(decision[key], frozen[key], key)
        seeds = decision["holdout"]["seeds"]
        _same(digest(seeds), exp["holdoutCommitment"], "holdout_draw")
        before = reproduce(problem, path, adapter.BASELINE_RULE, seeds)
        after = reproduce(problem, path, winner["receipt"]["response"]["rule"], seeds)
        outcome = adapter.assess(before, after, seeds, trial["regression"])
        _same(decision["holdout"], outcome["holdout"], "holdout")
        status, reason = outcome["status"], outcome["reason"]
    _same(
        [state["status"], decision["reason"], decision["eligible"]],
        [status, reason, status == "eligible"],
        "verdict",
    )
    if state["review"] is not None:
        review = state["review"].copy()
        recorded = review.pop("digest")
        _same(recorded, digest(review), "review")
        _same(review["patchSha256"], decision["patchSha256"], "review_patch")
        _same(review["branch"], "codex/review-" + exp["runId"], "review_branch")
        _same(
            [review["gate"]["exit"], review["regression"]["exit"], status],
            [0, 0, "eligible"],
            "review_gate",
        )
    return state


def verify(root: Path, folder: Path) -> dict:
    with tempfile.TemporaryDirectory(prefix="rsi-verify-") as temp:
        try:
            return _verify(root, folder, Path(temp))
        except (KeyError, TypeError, IndexError, FileNotFoundError) as exc:
            raise ValueError("malformed_record") from exc
