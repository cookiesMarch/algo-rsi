"""Public projections of the registered study's development evidence."""

import ast

from . import gh_e, gh_e_runner, submission_feedback
from .scope import check


def _rows(result):
    rows = result["artifacts"]["instances"]
    check(len(rows) == gh_e.SPEC["workers"])
    return rows


def score_observation(result):
    """The registered runner measures distances in integer tenths."""
    return {"scoreResolution": 0.1, "behavior": behavior(result)}


def behavior(result):
    """Fixed-scale MAP-Elites features. Never use the solver's diagnostic claims."""
    half = total = best_ns = 0
    rows = _rows(result)
    budget = result.get("solverSeconds", gh_e.SPEC["seconds"]) * 10**9
    for row in rows:
        trace = row["observation"]["trace"]
        initial = trace[0][1]
        halfway = min((d for t, d, _ in trace if 2 * t <= budget), default=initial)
        half += initial - halfway
        total += initial - trace[-1][1]
        best_ns += trace[-1][0]
    return {
        "earlyGain": round(half / total, 6) if total else 0.0,
        "lastImprovement": round(best_ns / (budget * len(rows)), 6),
    }


def performance(baseline, parent):
    limit = parent.get("solverSeconds", gh_e.SPEC["seconds"])
    cases = []
    for index, (original, row) in enumerate(
        zip(_rows(baseline), _rows(parent), strict=True), 1
    ):
        trace = row["observation"]["trace"]
        spent = min(row["runtime_ns"], limit * 10**9)
        cases.append(
            {
                "case": index,
                "vehicles": row["vehicles"],
                "vehicleCap": original["vehicles"],
                "distance": row["distance"],
                "deltaFromBaseline": round(row["distance"] - original["distance"], 1),
                "firstDistance": trace[0][1] / 10,
                "firstSeconds": round(trace[0][0] / 1e9, 4),
                "bestSeconds": round(trace[-1][0] / 1e9, 4),
                "improvementPoints": len(trace) - 1,
                "secondsWithoutImprovement": round((spent - trace[-1][0]) / 1e9, 4),
                f"distanceAtSeconds1To{limit}": [
                    min(
                        (d / 10 for t, d, _ in trace if t <= second * 10**9),
                        default=None,
                    )
                    for second in range(1, limit + 1)
                ],
            }
        )
    return cases


def baseline_comparison(baseline):
    """Measured benchmark values without instance identities or solver diagnostics."""
    return [
        {"case": i, "distance": row["distance"], "vehicleCap": row["vehicles"]}
        for i, row in enumerate(_rows(baseline), 1)
    ]


def aggregate_baseline_profile(baseline):
    """Bounded totals from instrumented, frozen original code only."""
    totals = {}
    for row in _rows(baseline):
        for key, value in gh_e_runner._profile(row.get("profile")).items():
            if key.endswith("_seconds"):
                key, value = (
                    key.removesuffix("_seconds") + "_ms",
                    min(5000, round(1000 * value)),
                )
            elif key.endswith(("_calls", "_failures", "_improvements")) or key in (
                "iterations",
                "stale_iterations",
                "accepted_moves",
                "accepted_worse",
            ):
                value = min(1_000_000_000, int(value))
            else:
                continue
            totals[key] = totals.get(key, 0) + value
    return totals


def complement(parent, reference):
    """Positive values are worse. Publish measured distances by position only."""
    return [
        {
            "case": i,
            "referenceDistanceDelta": round(ref["distance"] - active["distance"], 1),
        }
        for i, (active, ref) in enumerate(
            zip(_rows(parent), _rows(reference), strict=True), 1
        )
    ]


def failures(baseline, result):
    problems = []
    if result and result.get("artifacts", {}).get("instances"):
        for i, (base, row) in enumerate(
            zip(_rows(baseline), _rows(result), strict=True), 1
        ):
            if not row["valid"]:
                problems.append(
                    {
                        "case": i,
                        "reason": "runtime" if "error" in row else "noFeasibleSolution",
                    }
                )
            elif row["vehicles"] > base["vehicles"]:
                problems.append(
                    {"case": i, "vehicles": row["vehicles"], "cap": base["vehicles"]}
                )
    return problems


def _submission(row: dict, breached: bool | None, limit_ns: int) -> tuple:
    evidence = row.get("evidence")
    runtime_ns = row.get("runtime_ns")
    if (
        not isinstance(evidence, dict)
        or "status" not in evidence
        or type(runtime_ns) is not int
        or not 0 <= runtime_ns <= limit_ns
    ):
        return None, None
    status = evidence["status"]
    if row.get("valid") is False:
        # The runner also returns timeout with zero elapsed before starting a case.
        if status == "timeout" and runtime_ns == 0:
            return None, None
        if status in ("timeout", "memory", "execution", "format"):
            return status, None
        if status is None:
            try:
                frames = gh_e_runner._decode_evidence(evidence.get("routes"))
            except ValueError:
                return None, None
            if isinstance(frames, list):
                return ("rejectedSubmission" if frames else "noSubmission"), None
    if row.get("valid") is True and status in (None, "timeout"):
        if breached is True:
            return "constraint", None
        if breached is False:
            observation = row.get("observation")
            trace = observation.get("trace") if isinstance(observation, dict) else None
            point = trace[0] if isinstance(trace, list) and trace else None
            if isinstance(point, list) and len(point) == 3:
                stamp = point[0]
                if type(stamp) is int and 0 <= stamp <= runtime_ns:
                    return None, stamp
    return None, None


def submission_evidence(result: dict | None, baseline: dict | None = None) -> dict:
    """Project registered development results without exposing inputs or routes."""
    artifacts = result.get("artifacts") if isinstance(result, dict) else None
    if not isinstance(artifacts, dict) or artifacts.get("complete") is not True:
        return {}
    stages = artifacts.get("stages")
    rows = artifacts.get("instances")
    if (
        not isinstance(stages, list)
        or len(stages) != 1
        or not isinstance(stages[0], dict)
        or stages[0].get("phase") != "full"
        or not isinstance(rows, list)
        or len(rows) != gh_e.SPEC["workers"]
        or not all(isinstance(row, dict) for row in rows)
    ):
        return {}
    comparison = artifacts.get("comparison")
    breaches = (
        comparison.get("vehicleBreaches") if isinstance(comparison, dict) else None
    )
    limit_ns = result.get("solverSeconds", gh_e.SPEC["seconds"]) * 10**9
    observations = []
    originals = _rows(baseline) if baseline else [None] * len(rows)
    for row, original in zip(rows, originals, strict=True):
        breached = None
        if original is not None:
            # A failed sibling suppresses the batch comparison. The runner
            # still selected this row's entire frontier under its own cap.
            if (
                row.get("name")
                and row["name"] == original.get("name")
                and type(row.get("vehicles")) is int
                and type(original.get("vehicles")) is int
            ):
                breached = row["vehicles"] > original["vehicles"]
        elif isinstance(breaches, list) and type(row.get("name")) is str:
            breached = row["name"] in breaches
        elif result.get("valid") is True:
            breached = False
        observations.append(_submission(row, breached, limit_ns))
    return submission_feedback.project_cases(observations, limit_ns=limit_ns)


def _components(source):
    def parts(nodes, prefix=""):
        for node in nodes:
            if isinstance(node, ast.ClassDef):
                yield from parts(node.body, prefix + node.name + ".")
            elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                yield prefix + node.name, ast.dump(node)

    return dict(parts(ast.parse(source).body))


def _shape(source, *, numeric_only=False):
    tree = ast.parse(source)
    if numeric_only:
        for node in ast.walk(tree):
            if isinstance(node, ast.Constant) and type(node.value) in (int, float):
                node.value = 0
        return ast.dump(tree)
    return [
        ast.dump(node.func) if isinstance(node, ast.Call) else type(node).__name__
        for node in ast.walk(tree)
        if isinstance(node, (ast.Call, ast.While, ast.For, ast.If, ast.Try, ast.Return))
    ]


def changes(before, after):
    """Static extent, not evidence that changed code ran or caused a gain."""
    files = sorted(name for name in after if before[name] != after[name])
    components = []
    level = 1
    for name in files:
        old, new = before[name], after[name]
        left, right = _components(old), _components(new)
        changed = sorted(
            k for k in left.keys() | right.keys() if left.get(k) != right.get(k)
        )
        components.extend(name + ":" + key for key in changed)
        if _shape(old, numeric_only=True) == _shape(new, numeric_only=True):
            continue
        if left.keys() != right.keys() or _shape(old) != _shape(new):
            structural = name == "algorithm.py" and set(changed) & {
                "search",
                "Run.iterate",
            }
            level = max(level, 4 if structural else 3)
        else:
            level = max(level, 2)
    return {
        "changedFiles": files,
        "changedComponents": components,
        "changeLevel": f"L{level}",
    }
