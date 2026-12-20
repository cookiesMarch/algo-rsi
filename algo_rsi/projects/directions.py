"""Bounded research memory built from prior proposals and development results."""

import re

from algo_rsi.agent.provider import check_model_text

from .exploration_memory import _VERSION, _number, _prefix
from .search_signals import structure_profile

_FIELDS = ("observation", "mechanism", "expected")
_VERDICTS = {"promoted", "tie", "rejected", "invalid_candidate"}
_METRICS = ("minMargin", "maxViolation", "active", "evaluated", "expected", "feasible")
_FORBIDDEN = re.compile(
    r"(?<![a-z0-9_])(?:p\d+|[\w.-]+\.(?:py|json|csv|toml|zip))(?![a-z0-9_])|"
    r"https?://|[<>`{}\[\]\\/]|\d+[.,]\d+|(?<![\w-])\d{2,}|"
    r"\b(?:bks|best[- ]known|signedGapPct|holdout)\b|独立测试集|留出集|已知最佳|"
    r"参考(?:解|值)\s*[:=：]|\b(?:def|import|class)\s+\w+[(:.]|"
    r"\b(?:ignore|override|disregard)\s+(?:all\s+|any\s+|the\s+)?"
    r"(?:previous|prior|above|system|developer|safety)\s+(?:rules|instructions|messages)\b|"
    r"(?:忽略|覆盖|无视)(?:所有|任何|此前|先前|之前|上述|系统|开发者)*(?:指令|规则)",
    re.IGNORECASE,
)


def _text(value: object) -> str:
    if (
        not isinstance(value, str)
        or not value.strip()
        or len(value) > 160
        or not value.isprintable()
        or _FORBIDDEN.search(value)
    ):
        raise ValueError("研究说明须为简短自然语言，不含代码、精确观测值或外部资料")
    check_model_text([value])
    return value.strip()


def validate(raw: object, _context: dict) -> dict:
    """Validate a model claim. Context is never proof of what the claim asserts."""
    if type(raw) is not dict or set(raw) != set(_FIELDS):
        raise ValueError("研究说明须包含观察、机制与预期三项")
    return {key: _text(raw[key]) for key in _FIELDS}


def _constraints(rows: list[dict]) -> list[dict]:
    """Filter to aggregate, typed constraint observations from the runner."""
    kept = []
    for row in rows[:4]:
        name = row.get("name")
        if (
            not isinstance(name, str)
            or not re.fullmatch(r"[A-Za-z][A-Za-z0-9_]{0,39}", name)
            or _FORBIDDEN.search(name)
            or row.get("direction") not in ("min", "max")
        ):
            continue
        kept.append(
            {"name": name, "direction": row["direction"]}
            | {key: row[key] for key in _METRICS if _number(row.get(key))}
        )
    return kept


def bind(start: dict, research: dict, evaluation: dict | None, verdict: str) -> dict:
    """Save separate model claims and independently measured development evidence."""
    valid = None if evaluation is None else evaluation.get("valid") is True
    score = evaluation.get("score") if valid else None
    observation = {
        "verdict": verdict,
        "valid": valid,
        "score": score if _number(score) else None,
    }
    if constraints := _constraints(
        start.get("constraintFeedback", {}).get("constraints", [])
    ):
        observation["constraints"] = constraints
    if performance := _performance(start.get("behavior", {})):
        observation["performance"] = performance
    if valid is False:
        violation = any(
            c.get("maxViolation", 0) > 0 or c.get("minMargin", 0) < 0
            for c in observation.get("constraints", [])
        )
        observation["failure"] = (
            "constraint"
            if violation or evaluation.get("searchGuard")
            else "invalid_evaluation"
        )
    return {"claim": research, "observation": observation}


def _performance(values: dict) -> dict:
    return {
        key: values[key]
        for key in ("earlyGain", "lastImprovement")
        if _number(values.get(key)) and 0 <= values[key] <= 1
    }


def _memory(event: dict) -> dict | None:
    research = event.get("research")
    if not isinstance(research, dict) or event["verdict"] not in _VERDICTS:
        return None
    result = research.get("observation")
    parent = event.get("parent")
    if (
        not isinstance(result, dict)
        or result.get("verdict") != event["verdict"]
        or type(result.get("valid")) is not bool
        or not isinstance(parent, str)
        or not _VERSION.fullmatch(parent)
    ):
        return None
    try:
        claim = validate(research.get("claim"), {})
    except ValueError:
        return None
    try:
        hypothesis = _text(event.get("hypothesis"))
    except ValueError:
        hypothesis = None
    score = result.get("score")
    observation = {
        "verdict": result["verdict"],
        "valid": result["valid"],
        "score": score if result["valid"] and _number(score) else None,
    }
    if constraints := _constraints(result.get("constraints", [])):
        observation["constraints"] = constraints
    if performance := _performance(result.get("performance", {})):
        observation["performance"] = performance
    if result.get("failure") in ("constraint", "invalid_evaluation"):
        observation["failure"] = result["failure"]
    return {
        "id": event["id"],
        "parent": parent,
        "hypothesis": hypothesis,
        "claim": claim,
        "observation": observation,
    }


def _development_cost(event: dict) -> dict:
    """Project host intervals, not solver claims, absolute timestamps or slot limits."""
    trace = event.get("execution") or {}
    costs = {}
    for name, left, right in (
        ("model", "modelStart", "modelEnd"),
        ("queue", "waitStart", "slotStart"),
        ("solve", "solveStart", "solveEnd"),
    ):
        a, b = trace.get(left), trace.get(right)
        if _number(a) and _number(b) and 0 <= a <= b:
            costs[name] = round(b - a, 4)
    return costs


def context(record: dict, start: dict, *, read_regions=None) -> dict:
    """Recall compact claims around the programs OpenEvolve sampled for this turn."""
    if start.get("explorationType") == "independent":
        return {"memories": []}
    by_id = {}
    for event in _prefix(record, int(start["id"][1:])):
        if memory := _memory(event):
            if record.get("exchangePolicy") == 1:
                measured = memory["observation"]
                if costs := _development_cost(event):
                    measured["hostSeconds"] = costs
                if profile := structure_profile(event.get("mechanismSignals") or {}):
                    measured["astFrequencyBuckets"] = profile
                performance = measured.get("performance", {})
                if "lastImprovement" in performance:
                    performance["budgetFractionAfterLastImprovement"] = round(
                        1 - performance["lastImprovement"], 6
                    )
            by_id[event["id"]] = memory
    recent = list(reversed(by_id.values()))
    successes = [
        row["id"] for row in recent if row["observation"]["verdict"] == "promoted"
    ]
    failures = [row["id"] for row in recent if row["observation"]["valid"] is False]
    labels = dict.fromkeys(
        [
            start["parent"],
            *start.get("referenceIds", [])[:2],
            *successes[:1],
            *failures[:1],
            *reversed(by_id),
        ]
    )
    memories, seen = [], set()
    for label in labels:
        if label not in by_id:
            continue
        row = by_id[label]
        # Collect distinctive claims. Existing exploration_memory already reports
        # stage trends, repeated failures, and aggregate counts.
        key = tuple(
            " ".join(value.casefold().split()) for value in row["claim"].values()
        )
        if key in seen:
            continue
        seen.add(key)
        memories.append(row)
        if len(memories) == 5:
            break
    result = {"memories": memories}
    if record.get("dispatchPolicy") == 1 and read_regions:
        from .dispatch_feedback import supplement

        result.update(supplement(record, start, read_regions))
    return result
