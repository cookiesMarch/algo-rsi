"""Paired holdout evaluation. The caller must freeze the winner before assess()."""

from math import isfinite
from statistics import mean, pstdev

from . import runtime


def prepare(development_cases: list, test_format: str, test_text: str) -> list:
    """Validate disjoint input without running either algorithm on the test set."""
    cases = runtime.parse_data(test_format, test_text)
    # At most 20 per split. Equality handles nested JSON and reordered CSV columns.
    for i, case in enumerate(cases):
        if case in development_cases:
            raise ValueError(f"独立测试集第 {i + 1} 例与开发集重合，请更换实例")
        if case in cases[:i]:
            raise ValueError(f"独立测试集第 {i + 1} 例重复，请去重")
    return cases


def assess(
    baseline_source: str,
    candidate_source: str,
    evaluator: str,
    test_cases: list,
    direction: str,
) -> dict:
    """Use original score units. A positive paired gain always favors the candidate."""
    if direction not in ("min", "max"):
        raise ValueError("请选择最小化或最大化")
    before = runtime.evaluate(baseline_source, evaluator, test_cases)
    after = runtime.evaluate(candidate_source, evaluator, test_cases)
    rows = []
    gains = []
    for i, (a, b) in enumerate(zip(before["scores"], after["scores"], strict=True), 1):
        gain = None
        if a is not None and b is not None:
            gain = a - b if direction == "min" else b - a
            if not isfinite(gain):
                raise ValueError("独立测试集分差超出数值范围")
            gains.append(gain)
        rows.append(
            {"id": f"test-{i:02d}", "baseline": a, "candidate": b, "gain": gain}
        )

    invalid = len(rows) - len(gains)
    losses = sum(g < 0 for g in gains)
    if invalid:
        reason = "invalid"
    elif losses:
        reason = "regression"
    elif (
        after["score"] < before["score"]
        if direction == "min"
        else after["score"] > before["score"]
    ):
        reason = "passed"
    else:
        reason = "no_gain"

    worst = min(rows, key=lambda r: r["gain"]) if not invalid else None
    return {
        "passed": reason == "passed",
        "reason": reason,
        "count": len(rows),
        "baseline": before["score"],
        "candidate": after["score"],
        "wins": sum(g > 0 for g in gains),
        "ties": gains.count(0),
        "losses": losses,
        "invalid": invalid,
        "meanGain": mean(gains) if not invalid else None,
        "stdGain": pstdev(gains) if not invalid and len(gains) > 1 else None,
        "worstCase": worst["id"] if worst else None,
        "worstLoss": max(0, -worst["gain"]) if worst else None,
        "rows": rows,
    }
