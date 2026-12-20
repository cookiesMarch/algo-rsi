"""Project verified development evidence onto a bounded search feedback schema."""

from fractions import Fraction
from itertools import combinations
from math import hypot, nextafter

from . import gh_e

_CIRCLE_COUNT = 26
_CIRCLE_ACTIVE_TOLERANCE = 1e-8


def _summary(name, direction, margins, expected, active_tolerance=0):
    # Slack is positive on the compliant side regardless of constraint direction.
    feasible = sum(margin >= 0 for margin in margins)
    return {
        "name": name,
        "direction": direction,
        "minMargin": min(margins),
        "maxViolation": max(0, -min(margins)),
        "active": sum(0 <= margin <= active_tolerance for margin in margins),
        "activeTolerance": active_tolerance,
        "evaluated": len(margins),
        "expected": expected,
        "feasible": feasible,
        "feasibleRate": feasible / len(margins),
    }


def _circle_feedback(evaluation):
    artifacts = evaluation.get("artifacts", {})
    if artifacts.get("feasibility", {}).get("checked") is not True:
        return []
    rows = artifacts.get("circles")
    if type(rows) is not list or len(rows) != _CIRCLE_COUNT:
        return []
    if any(
        type(row) is not list
        or len(row) != 3
        or any(type(value) not in (int, float) or not -1 <= value <= 2 for value in row)
        or row[2] <= 0
        for row in rows
    ):
        return []
    circles = [tuple(map(Fraction, row)) for row in rows]
    # Each boundary is a separate constraint; do not expose which circle is active.
    boundary = [
        float(margin)
        for x, y, r in circles
        for margin in (x - r, 1 - x - r, y - r, 1 - y - r)
    ]
    separation = []
    for (x, y, r), (u, v, s) in combinations(circles, 2):
        squared_distance = (x - u) ** 2 + (y - v) ** 2
        squared_slack = squared_distance - (r + s) ** 2
        # Compute the sign exactly, including tangencies and near overlaps.
        # The denominator converts squared distance slack to length units.
        denominator = hypot(float(x - u), float(y - v)) + float(r + s)
        margin = float(squared_slack / Fraction(denominator))
        separation.append(
            nextafter(0.0, -1.0) if margin == 0 and squared_slack < 0 else margin
        )
    return [
        _summary(name, "max", margins, len(margins), _CIRCLE_ACTIVE_TOLERANCE)
        for name, margins in (("boundary", boundary), ("separation", separation))
    ]


def _development_rows(evaluation):
    artifacts = evaluation.get("artifacts", {})
    stages = artifacts.get("stages")
    rows = artifacts.get("instances")
    if (
        artifacts.get("complete") is True
        and type(stages) is list
        and len(stages) == 1
        and stages[0].get("phase") == "full"
        and type(rows) is list
        and len(rows) == gh_e.SPEC["workers"]
    ):
        return rows
    return []


def _vehicle_feedback(baseline, evaluation):
    if (
        baseline.get("baselineSource") != gh_e.BASELINE_SOURCE
        or baseline.get("valid") is not True
    ):
        return []
    cases = []
    for index, (original, current) in enumerate(
        zip(_development_rows(baseline), _development_rows(evaluation)), 1
    ):
        cap = original.get("vehicles")
        measured = current.get("vehicles")
        if (
            original.get("name") == current.get("name")
            and original.get("valid") is True
            and current.get("valid") is True
            and type(cap) is int
            and type(measured) is int
            and 0 < cap <= 1000
            and 0 < measured <= 1000
        ):
            cases.append({"case": index, "limit": cap, "value": measured})
    if not cases:
        return []
    margins = [case["limit"] - case["value"] for case in cases]
    return [
        _summary("vehicles", "min", margins, gh_e.SPEC["workers"]) | {"cases": cases}
    ]


def summarize(record: dict, evaluation: dict | None) -> dict:
    """Accept an internally verified record and its development evaluation only.

    No filesystem reads, candidate diagnostics, or user-defined metric names.
    Callers must pass the result from the development evaluator, never a
    holdout artifact, and apply their existing authorization before sending.
    """
    constraints = []
    if evaluation and record.get("feedbackProfile") == "circle-v1":
        constraints = _circle_feedback(evaluation)
    elif (
        evaluation
        and record.get("study") == gh_e.spec(record.get("config", {}))
        and record.get("snapshot") == gh_e.PROJECT_SHA
    ):
        constraints = _vehicle_feedback(record.get("baseline", {}), evaluation)
    if not constraints:
        return {"status": "unknown", "constraints": []}
    complete = all(row["evaluated"] == row["expected"] for row in constraints)
    return {"status": "observed" if complete else "partial", "constraints": constraints}
