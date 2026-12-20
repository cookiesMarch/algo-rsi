"""Build a bounded proposal context from authorized regions and development outcomes."""

import difflib
import json
from collections.abc import Callable, Sequence
from hashlib import sha256
from math import isfinite
from typing import Any

from openevolve.database import Program

from algo_rsi.agent.provider import check_model_text

from . import design_tasks, mechanisms
from .scope import check

POLICY = {"version": 1, "referenceLimit": 4}
ADAPTIVE_POLICY = POLICY | {"version": 3, "referenceFormat": "mechanisms"}
PHASED_POLICY = ADAPTIVE_POLICY | {"version": 4}
AUTONOMOUS_POLICY = ADAPTIVE_POLICY | {"version": 5}
HISTORY_LIMIT = 8
DIFF_BYTES = 3072

type JournalFields = dict[str, Any]
type RegionSources = dict[str, str]
type DevelopmentScreening = Callable[[JournalFields], JournalFields]


def policy(
    strategy: JournalFields, frozen: JournalFields | None = None
) -> JournalFields:
    if strategy.get("searchMode") != "adaptive":
        return POLICY
    if frozen is None:
        return AUTONOMOUS_POLICY
    # Direct callers without a frozen policy predate phased scheduling.
    saved = frozen.get("qualityContext", ADAPTIVE_POLICY)
    check(
        saved in (ADAPTIVE_POLICY, PHASED_POLICY, AUTONOMOUS_POLICY),
        "自适应搜索的上下文版本或配置不匹配",
    )
    if saved == AUTONOMOUS_POLICY:
        return AUTONOMOUS_POLICY
    return PHASED_POLICY if saved == PHASED_POLICY else ADAPTIVE_POLICY


def design_task(
    record: JournalFields,
    start: JournalFields,
    references: Sequence[tuple[str, Program]],
    audit: JournalFields | None,
) -> str:
    if policy(record["strategy"], record) in (PHASED_POLICY, AUTONOMOUS_POLICY):
        from . import phase_schedule

        labels = [program.id.split(":")[0] for _, program in references]
        decision = phase_schedule.decide(record, start | {"referenceIds": labels})
        # A helper module can have frozen external callers whose API is not
        # represented by the solver entry. Keep the real parent available.
        cfg = record.get("config", {})
        entry = cfg.get("entry", "").partition(":")[0]
        if (
            decision["task"] == "independent"
            and record.get("qualityContext") == AUTONOMOUS_POLICY
            and record.get("study", {}).get("algorithmMode") != "full"
            and any(t != entry + "#module" for t in cfg.get("targets", []))
        ):
            decision = decision | {
                "task": "innovation",
                "drawnTask": "independent",
                "fallback": "externalCallers",
            }
        # Only the task and its existing instructions belong in provider input.
        if audit is not None:
            audit["phaseDecision"] = decision
        return decision["task"]
    return design_tasks.task_for(record["strategy"]["seed"], int(start["id"][1:]))


def prior_events(record: JournalFields, start: JournalFields) -> list[JournalFields]:
    # On replay the record already includes turns beyond the one being rebuilt.
    return record.get("events", [])[: int(start["id"][1:]) - 1]


def switch_mechanism(
    events: Sequence[JournalFields], start: JournalFields
) -> str | None:
    if start.get("parentSelection") == "newBestFollowup" or len(events) < 2:
        return None
    stalled = {"duplicate", "invalid_response", "invalid_candidate", "rejected", "tie"}
    return (
        "Recent attempts repeated, failed, or did not improve. Try a different "
        "algorithm mechanism while preserving the authorized scope and constraints."
        if all(event["verdict"] in stalled for event in events[-2:])
        else None
    )


def _diff(before: RegionSources, after: RegionSources) -> JournalFields:
    check(before.keys() == after.keys(), "参考程序超出了已授权选区")
    check_model_text(after.values())
    lines = (
        line
        for name, source in sorted(before.items())
        if after[name] != source
        for line in difflib.unified_diff(
            source.splitlines(),
            after[name].splitlines(),
            f"parent/{name}",
            f"reference/{name}",
            n=0,
            lineterm="",
        )
    )
    diff = "\n".join(lines)
    raw = diff.encode()
    return {
        "diff": raw[:DIFF_BYTES].decode(errors="ignore"),
        "truncated": len(raw) > DIFF_BYTES,
    }


def _outcome(
    event: JournalFields, screening: DevelopmentScreening | None
) -> JournalFields:
    result = event.get("evaluation")
    guard = result and result.get("searchGuard")
    outcome = {
        "id": event["id"],
        "parent": event["parent"],
        "verdict": event["verdict"],
        "score": None,
    }
    if result is None:
        return outcome
    if guard:
        outcome["failure"] = "search_guard"
        if screening is None:
            outcome["observedScore"] = guard["observedScore"]
    complete = True
    if screening is not None:
        complete = result["artifacts"]["complete"]
        metrics = screening(result)
        if not complete:
            metrics.pop("meanGainPct", None)
        outcome["screening"] = metrics | {"complete": complete}
    if complete and result["valid"] and not guard:
        outcome["score"] = result["score"]
    return outcome


def research_feedback(record: JournalFields, start: JournalFields) -> JournalFields:
    """Bounded development observations. Never include raw judge messages or outputs."""
    from . import constraint_feedback

    prior = prior_events(record, start)
    labels = {"P00", start["parent"], *(e["id"] for e in prior[-3:])}
    by_version = {"P00": record["baseline"]}
    by_version.update(
        {e["id"]: e.get("evaluation") for e in prior if e["id"] in labels}
    )
    evidence = {}
    for label, result in by_version.items():
        report = constraint_feedback.summarize(record, result)
        if report.get("constraints"):
            evidence[label] = report
    return {
        "constraintsByVersion": evidence,
        "interpretation": (
            "Observed development results only. A positive margin means slack; "
            "a missing measurement is unknown. Form a testable hypothesis, "
            "then use measured changes to revise it. Never relax a hard rule."
        ),
    }


def sample(
    record: JournalFields,
    start: JournalFields,
    regions: RegionSources,
    references: Sequence[tuple[str, Program]],
    *,
    screening: DevelopmentScreening | None = None,
    audit: JournalFields | None = None,
    defer_reference_code: bool = False,
) -> tuple[JournalFields, list[JournalFields]]:
    active = policy(record.get("strategy", {}), record)
    adaptive = active is not POLICY
    check(len(references) <= active["referenceLimit"])
    events = prior_events(record, start)
    by_id = {event["id"]: event for event in events}
    ancestry = []
    parent = by_id.get(start["parent"])
    while parent and len(ancestry) < 3:
        ancestry.append(_outcome(parent, screening))
        parent = by_id.get(parent["parent"])
    refs = []
    if adaptive:
        from . import exploration_memory

        task = design_task(record, start, references, audit)
        independent = task == "independent"
        parent_event = by_id.get(start["parent"])
        parent_result = (
            parent_event["evaluation"] if parent_event else record["baseline"]
        )
    for role, program in references:
        label = program.id.split(":")[0]
        event = by_id.get(label)
        check(event is not None or label == "P00")
        measured = event["evaluation"] if event else record["baseline"]
        check(measured and measured["valid"])
        reference = {
            "id": label,
            "role": role,
            "island": event["island"] if event else 1,
            "score": measured["score"],
            "sourceSha256": sha256(program.code.encode()).hexdigest(),
        }
        if adaptive:
            delta = measured["score"] - parent_result["score"]
            reference["feedback"] = {
                "parentScore": parent_result["score"],
                "referenceMinusParent": delta if isfinite(delta) else None,
                "verdict": event["verdict"] if event else "baseline",
            }
        if adaptive and independent:
            reference["codeWithheld"] = True
        elif not defer_reference_code:
            reference.update(_reference_code(regions, program.code, adaptive))
        refs.append(reference)
    context = {
        "version": active["version"],
        "references": refs,
        "ancestry": ancestry,
        "guidance": None
        if active in (PHASED_POLICY, AUTONOMOUS_POLICY)
        else switch_mechanism(events, start),
    }
    if adaptive:
        context["explorationType"] = task
        context["suggestion"] = design_tasks.SUGGESTIONS[task]
        context["explorationMemory"] = exploration_memory.summarize(record, start)
        if active is AUTONOMOUS_POLICY and independent:
            context["baselineScore"] = record["baseline"]["score"]
        if active is AUTONOMOUS_POLICY and not independent:
            context["developmentEvidence"] = research_feedback(record, start)
        context["referenceMeaning"] = (
            "Only reference identifiers and measured outcomes are shown for independent design."
            if independent
            else "References group complete changed code or patches and mark any omissions. "
            "Score differences compare measured versions, not causal effects of changes."
        )
    if screening is not None:
        context["screeningMeaning"] = (
            "Screening lists anonymous development cases in evaluation order. "
            "Only complete valid evaluations have comparable scores."
        )
    return context, [_outcome(event, screening) for event in events[-HISTORY_LIMIT:]]


def _reference_code(regions, source, adaptive):
    after = json.loads(source)
    return mechanisms.compare(regions, after) if adaptive else _diff(regions, after)


def references_from_transport(context, regions, pool):
    """Build the approved excerpts from the code a worker actually received."""
    refs = []
    for reference in context["references"]:
        if reference.get("codeWithheld"):
            refs.append(reference)
            continue
        key = reference["sourceSha256"]
        check(key in pool, "stale_inspirations")
        projection = _reference_code(
            regions, pool[key], context["version"] != POLICY["version"]
        )
        refs.append(reference | projection)
    return context | {"references": refs}


def evidence(context: JournalFields, prompt: str) -> JournalFields:
    refs = [
        {k: ref[k] for k in ("id", "role", "island", "sourceSha256")}
        | (mechanisms.evidence(ref) if "mechanisms" in ref else {})
        | ({"codeWithheld": True} if ref.get("codeWithheld") else {})
        | (
            {"promptWithheld": True}
            if context["version"] == 5 and ref.get("codeWithheld")
            else {}
        )
        for ref in context["references"]
    ]
    return {
        "references": refs,
        "referenceIds": [ref["id"] for ref in refs if not ref.get("promptWithheld")],
        "promptVersion": context["version"],
        **(
            {"explorationType": context["explorationType"]}
            if "explorationType" in context
            else {}
        ),
        "promptSha256": sha256(prompt.encode()).hexdigest(),
    }
