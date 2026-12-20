"""Bounded, anonymized observations from an experiment's development prefix."""

import re
from collections import Counter, defaultdict
from hashlib import sha256
from math import isfinite

_TASKS = ("deepen", "innovation", "combination", "independent")
_VERDICTS = {
    "duplicate",
    "invalid_candidate",
    "invalid_response",
    "timeout",
    "promoted",
    "rejected",
    "tie",
}
_VERSION = re.compile(r"P[0-9]{2,4}")
_COMPONENT = re.compile(
    r"[a-zA-Z_][a-zA-Z_0-9/.-]{0,100}:[a-zA-Z_][a-zA-Z_0-9.]{0,100}"
)
# Free-form hypotheses are input data. For registered full-algorithm projects,
# classify only fixed categories; never echo arbitrary text or instructions.
_HYPOTHESES = (
    (
        "broadenCandidateSearch",
        re.compile(
            r"(?:所有|全部|更多|扩大).{0,16}(?:候选|路线|位置)|"
            r"(?:all|more|expand(?:ed)?).{0,20}(?:candidate|route|position)",
            re.IGNORECASE,
        ),
    ),
    (
        "reduceRepeatedWork",
        re.compile(r"缓存|增量|重复计算|cach(?:e|ing)|incremental", re.IGNORECASE),
    ),
    (
        "alterAcceptance",
        re.compile(r"接受准则|退火|acceptance|annealing", re.IGNORECASE),
    ),
)


def _number(value: object) -> bool:
    return (type(value) is int and abs(value) <= 2**53 - 1) or (
        type(value) is float and isfinite(value)
    )


def _prefix(record: dict, attempt: int) -> list[dict]:
    # Filter by version identity as well as list position. Replays have the
    # complete journal and may include an unfinished current entry.
    return [
        event
        for event in record.get("events", [])[: attempt - 1]
        if isinstance(event.get("id"), str)
        and _VERSION.fullmatch(event["id"])
        and 0 < int(event["id"][1:]) < attempt
        and event.get("phase") == "finished"
        and event.get("scope", "development") == "development"
        and event.get("verdict") in _VERDICTS
    ]


def _components(event: dict, full: bool) -> list[str]:
    if not full:
        return []
    return [
        sha256(value.encode()).hexdigest()[:12]
        for value in event.get("changedComponents", [])[:32]
        if isinstance(value, str) and _COMPONENT.fullmatch(value)
    ]


def _hypothesis(event: dict, full: bool) -> list[str]:
    text = event.get("hypothesis")
    if not full or not isinstance(text, str):
        return []
    return [label for label, pattern in _HYPOTHESES if pattern.search(text[:160])]


def _cases(record: dict) -> list[dict]:
    artifacts = record["baseline"].get("artifacts")
    rows = artifacts.get("instances") if isinstance(artifacts, dict) else None
    return (
        rows
        if isinstance(rows, list) and all(isinstance(row, dict) for row in rows)
        else []
    )


def _guards(record: dict, event: dict, registered: bool) -> list[tuple]:
    result = event.get("evaluation") or {}
    if result.get("valid") is not False:
        return []
    failures = (result.get("searchGuard") or {}).get("failures", [])
    if not failures:
        return []
    aggregate = record["config"].get("searchGuards", {})
    per_case = (
        record.get("proposalContext", {}).get("searchGuards", {}) if registered else {}
    )
    findings = []
    for item in failures:
        name, before, after = (item.get(key) for key in ("name", "baseline", "value"))
        if not _number(before) or not _number(after):
            continue
        case = None
        if "instance" in item:
            instance = item["instance"]
            if not isinstance(instance, str) or name not in per_case:
                continue
            rule = per_case[name]
            limits = rule.get("perInstance")
            if not isinstance(limits, list) or not all(
                _number(limit) for limit in limits
            ):
                continue
            known = {
                row["name"]: (i, row)
                for i, row in enumerate(_cases(record), 1)
                if isinstance(row.get("name"), str)
            }
            if instance not in known:
                continue
            case, baseline_row = known[instance]
            if len(limits) < case or baseline_row.get(name) != limits[case - 1]:
                continue
            direction, original = rule.get("direction"), limits[case - 1]
            rule_index = sorted(per_case).index(name) + 1
        else:
            if name not in aggregate:
                continue
            direction = aggregate[name]
            original = record["baseline"].get("metrics", {}).get(name)
            rule_index = sorted(aggregate).index(name) + 1
        if before != original or item.get("direction") != direction:
            continue
        if (direction == "min" and after > before) or (
            direction == "max" and after < before
        ):
            findings.append((rule_index, case or 0, direction, before, after))
    return findings


def _repeated(record: dict, events: list[dict], full: bool) -> list[dict]:
    groups = defaultdict(dict)
    for event in events:
        hypotheses = _hypothesis(event, full)
        for rule, case, direction, before, after in _guards(record, event, full):
            # Multiple changed components can explain a repeat. Keep the first
            # matching proposed mechanism separately from measured guard values.
            for component in _components(event, full) or [None]:
                for category in hypotheses or [None]:
                    key = (rule, case, direction, before, component, category)
                    groups[key][event["id"]] = after
    ranked = sorted(
        ((key, rows) for key, rows in groups.items() if len(rows) >= 2),
        key=lambda entry: (
            -len(entry[1]),
            -int(next(reversed(entry[1]))[1:]),
            str(entry[0]),
        ),
    )
    selected, covered = [], set()
    for (rule, case, direction, before, component, category), rows in ranked:
        signature = (rule, case, *rows)
        if signature in covered:
            continue
        covered.add(signature)
        selected.append(
            {
                "ruleIndex": rule,
                "direction": direction,
                "matchedAttempts": len(rows),
                **(
                    {
                        "developmentCaseIndex": case,
                        "baselineLimit": before,
                        "versions": [
                            {"id": label, "observed": value}
                            for label, value in list(rows.items())[-8:]
                        ],
                    }
                    if case
                    else {"versions": list(rows)[-8:]}
                ),
                **({"changedComponentFingerprint": component} if component else {}),
                **({"modelHypothesisCategory": category} if category else {}),
            }
        )
        if len(selected) == 4:
            break
    return selected


def _tradeoff(record: dict, events: list[dict], parent: str) -> dict | None:
    direction = record["config"].get("direction")
    if direction not in ("min", "max"):
        return None
    valid = {"P00": record["baseline"]}
    for event in events:
        evaluation = event.get("evaluation") or {}
        if evaluation.get("valid") is True and _number(evaluation.get("score")):
            valid[event["id"]] = evaluation
    for event in reversed(events):
        label, prior = event["id"], event.get("parent")
        if label not in valid or prior not in valid:
            continue
        current, previous = valid[label], valid[prior]
        if not _number(previous.get("score")):
            continue
        delta = current["score"] - previous["score"]
        if delta and isfinite(delta):
            return {
                "id": label,
                "comparedWith": prior,
                "parentScore": previous["score"],
                "candidateScore": current["score"],
                "direction": direction,
                "isActiveParent": label == parent,
            }
    return None


def _timing(record: dict, events: list[dict], parent: str, full: bool) -> dict | None:
    if not full:
        return None
    result = (
        record["baseline"]
        if parent == "P00"
        else next(
            (event.get("evaluation") for event in events if event["id"] == parent), None
        )
    )
    if not result or result.get("valid") is not True:
        return None
    seconds = record["study"].get("seconds")
    if not _number(seconds) or not 0 < seconds <= 3600:
        return None
    limit = seconds * 1_000_000_000
    count = late = 0
    for row in result.get("artifacts", {}).get("instances", []):
        trace = (row.get("observation") or {}).get("trace")
        if row.get("valid") is not True or not trace:
            continue
        first, best = trace[0][0], trace[-1][0]
        if not (_number(first) and _number(best) and 0 <= first <= best <= limit):
            continue
        count += 1
        late += best > limit * 0.75
    if not count:
        return None
    return {
        "version": parent,
        "source": "runnerAcceptedRouteTimestamps",
        "developmentCasesObserved": count,
        "bestAfterThreeQuarters": late,
        "solveSeconds": seconds,
        "interpretation": "Observed late best solutions can warrant investigating anytime performance; these timestamps do not identify an expensive operator.",
    }


def summarize(record: dict, start: dict) -> dict:
    """Project fixed-schema observations; only registered development evidence enters."""
    events = _prefix(record, int(start["id"][1:]))
    full = record.get("study", {}).get("algorithmMode") == "full"
    assigned = Counter(
        event["explorationType"]
        for event in events
        if event.get("explorationType") in _TASKS
    )
    seen = sum(assigned.values())
    return {
        "version": 1,
        "scope": "completedPriorDevelopmentAttempts",
        "attemptsObserved": len(events),
        "failureCounts": {
            key: sum(event["verdict"] == key for event in events)
            for key in ("duplicate", "invalid_candidate", "invalid_response", "timeout")
        },
        "repeatedGuardFailures": _repeated(record, events, full),
        "latestMeasuredParentComparison": _tradeoff(record, events, start["parent"]),
        "timingObservation": _timing(record, events, start["parent"], full),
        "taskCounts": dict.fromkeys(_TASKS, 0) | dict(assigned),
        "underexploredTasks": [
            task for task in _TASKS if seen >= 5 and not assigned[task]
        ],
        "interpretation": "Version comparisons and guard failures are observations. Hypothesis categories summarize proposals; neither establishes an individual change's effect.",
    }
