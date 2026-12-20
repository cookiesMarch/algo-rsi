"""Allocate one design task from completed development observations only."""

from math import isclose, isfinite
from random import Random

from . import environment, search_signals
from .exploration_memory import _prefix

_TASKS = ("deepen", "innovation", "combination", "independent")
_WEIGHTS = {
    "explore": (20, 30, 15, 35),
    "deepen": (50, 20, 20, 10),
    "breakthrough": (15, 30, 20, 35),
    "refine": (70, 10, 15, 5),
}


def _valid(event, *, registered):
    result = event.get("evaluation") or {}
    score = result.get("score")
    return (
        event["verdict"] in ("promoted", "tie", "rejected")
        and result.get("valid") is True
        and not result.get("searchGuard")
        # In ordinary projects all artifact keys belong to the user evaluator.
        and (
            not registered
            or (result.get("artifacts") or {}).get("complete", True) is True
        )
        and type(score) in (int, float)
        and isfinite(score)
    )


def _stale(record, events, valid_ids):
    # Accumulate small gains against the last material best. These thresholds
    # only steer task choice; ranking and the actual winner stay exact.
    anchor = record["baseline"]["score"]
    minimize = record["config"]["direction"] == "min"
    last_gain = 0
    for index, event in enumerate(events, 1):
        if event["id"] not in valid_ids:
            continue
        score = event["evaluation"]["score"]
        better = score < anchor if minimize else score > anchor
        if better and not isclose(score, anchor, rel_tol=1e-4, abs_tol=1e-12):
            anchor, last_gain = score, index
    return len(events) - last_gain


def _remaining(record, events, valid):
    strategy = record["strategy"]
    left = min(record["limit"] - len(events), strategy["iterations"] - valid)
    seconds = strategy["seconds"]
    if seconds:
        # Recent wall cost includes unsuccessful calls.
        elapsed = events[-1]["elapsed"] if events else 0
        before = events[-6]["elapsed"] if len(events) > 5 else 0
        cost = (elapsed - before) / max(1, min(len(events), 5))
        if environment.long_task(record["config"]):
            # The *last* turn must still have room for a full solve on admission.
            # Charge earlier turns at observed cost, conservatively until P01.
            room = seconds - elapsed - environment.turn_seconds(record["config"])
            affordable = 1 + int(room / (cost or environment.turn_seconds(record["config"])))
            left = min(left, affordable if room >= 0 else 0)
        elif cost > 0:
            # Ordinary searches have already admitted the current request.
            left = min(left, max(1, int((seconds - elapsed) / cost)))
    return max(0, left)


def _concentrated(recent):
    # Shared components or similar observed behavior are weak diversity
    # signals. No evidence is different from evidence of similarity.
    components = {
        tuple(sorted(e["changedComponents"]))
        for e in recent
        if e.get("changedComponents")
    }
    behavior = {
        tuple((key, round(value, 1)) for key, value in sorted(e["behavior"].items()))
        for e in recent
        if e.get("behavior")
    }
    return (
        len(components) == 1
        and all(e.get("changedComponents") for e in recent)
        or len(behavior) == 1
        and all(e.get("behavior") for e in recent)
    )


def _phase(events, remaining, stale, failures, branches):
    # Reserve the last estimated tenth (at least two calls) for refinement.
    if remaining <= 2 or remaining * 9 <= len(events):
        return "refine", "limited_budget"
    # Four recent trials include all three first stale attempts and their
    # successor. From five onwards, a shrinking failure count alone cannot
    # restore the deepen phase without another material improvement.
    if stale >= 3 and failures >= 2:
        return "breakthrough", "failures"
    if stale >= 4 and (branches == 1 or _concentrated(events[-4:])):
        return "breakthrough", "concentration"
    if stale >= 5:
        return "breakthrough", "stall"
    if stale < len(events):
        return "deepen", "recent_gain"
    return "explore", "initial"


def _adaptive_phase(
    events, remaining, stale, failures, branches, diversity, pressure, gain
):
    if remaining <= 2 or remaining * 9 <= len(events):
        return "refine", "limited_budget"
    if stale >= 3 and failures >= 2:
        return "breakthrough", "failures"
    if stale >= 4 and (branches == 1 or diversity is not None):
        return "breakthrough", "concentration"
    if stale >= 4 and pressure:
        return "breakthrough", "constraint_pressure"
    if stale >= 5:
        return "breakthrough", "stall"
    if stale < len(events):
        # A small but measurable gain supports precision work instead of
        # mistaking it for inactivity. This is a scale heuristic, not a score cutoff.
        if gain is not None and gain < 1e-5 and stale <= 2:
            return "refine", "measurable_fine_gain"
        return "deepen", "recent_gain"
    return "explore", "initial"


def _weights(phase, events, references, valid_ids, *, diversify=False):
    weights = list(_WEIGHTS[phase])
    if diversify:
        # Multiple branches converged on the same structure. Reserve more
        # attempts for independent mechanisms, without closing either route.
        weights = [weights[0] - 5, weights[1] + 5, weights[2] - 5, weights[3] + 5]
    if not references:
        weights[2] = 0
    for index, task in enumerate(_TASKS):
        trials = [e for e in events[-12:] if e.get("explorationType") == task][-4:]
        failed = sum(e["id"] not in valid_ids for e in trials)
        if failed >= 2 and failed * 3 >= 2 * len(trials):
            weights[index] //= 3
    # Largest remainders keep audited integer percentages equal to the draw.
    total = sum(weights)
    percentages = [100 * weight // total for weight in weights]
    order = sorted(range(len(weights)), key=lambda i: -(100 * weights[i] % total))
    for index in order[: 100 - sum(percentages)]:
        percentages[index] += 1
    return percentages


def decide(record: dict, start: dict) -> dict:
    """Rebuild from frozen settings, current references and the prior journal."""
    attempt = int(start["id"][1:])
    events = _prefix(record, attempt)
    valid_ids = {e["id"] for e in events if _valid(e, registered="study" in record)}
    remaining = _remaining(record, events, len(valid_ids))
    recent = events[-4:]
    failures = sum(e["id"] not in valid_ids for e in recent)
    branches = len(
        {e.get("selectionEvidence", {}).get("branch") or e["parent"] for e in recent}
    )
    current = (record.get("qualityContext") or {}).get("version") == 5
    details = {}
    diversify = False
    if current:
        stale, relative_gain = search_signals.progress(record, events, valid_ids)
        concentration = search_signals.concentration(recent)
        pressure = search_signals.constraint_pressure(recent)
        phase, reason = _adaptive_phase(
            events,
            remaining,
            stale,
            failures,
            branches,
            concentration,
            pressure,
            relative_gain,
        )
        diversify = (
            phase == "breakthrough" and branches >= 2 and concentration is not None
        )
        details = {
            "signals": {
                "concentration": concentration,
                "repeatedConstraintPressure": pressure,
                "lastMaterialRelativeGain": relative_gain,
            }
        }
    else:
        stale = _stale(record, events, valid_ids)
        phase, reason = _phase(events, remaining, stale, failures, branches)
    weights = _weights(
        phase, events, start.get("referenceIds"), valid_ids, diversify=diversify
    )
    rng = Random(f"phase:{record['strategy']['seed']}:{attempt}")
    return {
        "phase": phase,
        "reason": reason,
        "remaining": remaining,
        "weights": weights,
        "task": rng.choices(_TASKS, weights=weights)[0],
        "stale": stale,
        "failures": failures,
        "branches": branches,
        **details,
    }
