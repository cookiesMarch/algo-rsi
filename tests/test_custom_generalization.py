import json
import math

import pytest

from algo_rsi.custom.generalization import assess, prepare

BASE = 'def solve(case):\n    return case["a"]\n'
CHILD = 'def solve(case):\n    return case["b"]\n'
JUDGE = "def evaluate(case, result):\n    return result if result >= 0 else None\n"


def report(values, direction="min"):
    cases = [{"a": a, "b": b} for a, b in values]
    data = prepare([{"a": 8, "b": 5}], "json", json.dumps(cases))
    return assess(BASE, CHILD, JUDGE, data, direction)


def test_split_rejects_overlap_and_duplicate_across_formats():
    dev = [{"a": 1, "b": 2}]
    assert prepare(dev, "csv", "a,b\n4,2") == [{"a": 4, "b": 2}]
    with pytest.raises(ValueError, match="开发"):
        prepare(dev, "csv", "b,a\n2,1")
    with pytest.raises(ValueError, match="重复"):
        prepare(dev, "json", '[{"x":2,"y":0},{"y":0,"x":2.0}]')
    with pytest.raises(ValueError):
        prepare(dev, "json", "[]")


@pytest.mark.parametrize("direction", ["min", "max"])
def test_paired_gain_and_variability(direction):
    values = [(5, 1), (0, 0), (4, 2)]
    if direction == "max":
        values = [(b, a) for a, b in values]
    r = report(values, direction)
    assert r["passed"] and r["reason"] == "passed"
    assert r["count"] == 3 and r["invalid"] == 0
    assert (r["wins"], r["ties"], r["losses"]) == (2, 1, 0)
    assert [row["gain"] for row in r["rows"]] == [4, 0, 2]
    assert r["meanGain"] == 2 and r["stdGain"] == pytest.approx(math.sqrt(8 / 3))
    assert r["worstLoss"] == 0
    assert r["baseline"] == sum(a for a, _ in values)
    assert r["candidate"] == sum(b for _, b in values)
    json.dumps(r, allow_nan=False)


def test_better_total_does_not_hide_regression():
    r = report([(12, 2), (2, 5)])
    assert r["candidate"] < r["baseline"]
    assert not r["passed"] and r["reason"] == "regression"
    assert r["worstLoss"] == 3 and r["worstCase"] == "test-02"
    assert r["wins"] == r["losses"] == 1


def test_no_gain_and_single_case_do_not_claim_stability():
    r = report([(2, 2)])
    assert not r["passed"] and r["reason"] == "no_gain"
    assert r["stdGain"] is None and r["meanGain"] == 0


@pytest.mark.parametrize("bad", [(-1, 1), (2, -1)])
def test_invalid_case_blocks_and_never_counts_as_zero(bad):
    r = report([(3, 2), bad])
    assert not r["passed"] and r["reason"] == "invalid"
    assert r["invalid"] == 1 and r["wins"] == 1
    assert r["rows"][1]["gain"] is None
    assert r["meanGain"] is r["stdGain"] is r["worstLoss"] is None


def test_bad_direction_is_not_maximize():
    with pytest.raises(ValueError):
        report([(1, 3)], "other")


def test_scheduling_shift_reverses_order_in_an_unseen_case():
    baseline = 'def solve(case):\n    return case["short"] < case["long"]\n'
    child = """def solve(case):
    factor = 4 - case["weight"]
    return case["short"] * factor < case["long"] * factor
"""
    judge = """def evaluate(case, result):
    first = case["short"] if result else case["long"]
    return (first + case["short"] + case["long"]) * case["weight"]
"""
    tests = prepare(
        [{"short": 1, "long": 10, "weight": 3}],
        "csv",
        "short,long,weight\n1,10,5",
    )
    r = assess(baseline, child, judge, tests, "min")
    assert (r["baseline"], r["candidate"], r["worstLoss"]) == (60, 105, 45)
    assert r["reason"] == "regression" and not r["passed"]
