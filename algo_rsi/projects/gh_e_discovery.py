"""Public projections of the registered study's development evidence."""

import ast

from . import gh_e, gh_e_runner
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
    budget = gh_e.SPEC["seconds"] * 10**9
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
    cases = []
    for index, (original, row) in enumerate(
        zip(_rows(baseline), _rows(parent), strict=True), 1
    ):
        trace = row["observation"]["trace"]
        spent = min(row["runtime_ns"], gh_e.SPEC["seconds"] * 10**9)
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
                "distanceAtSeconds1To5": [
                    min(
                        (d / 10 for t, d, _ in trace if t <= second * 10**9),
                        default=None,
                    )
                    for second in range(1, 6)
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
