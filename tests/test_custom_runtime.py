import json
from pathlib import Path

import pytest

from algo_rsi.custom.runtime import evaluate, parse_data, validate_source

EXAMPLES = Path(__file__).resolve().parents[1] / "docs/final-demo/examples"
ALGO = (EXAMPLES / "algorithm.py").read_text()
JUDGE = (EXAMPLES / "evaluator.py").read_text()
CASES = json.loads((EXAMPLES / "data.json").read_text())


def test_example_and_feedback():
    for fmt in ("csv", "json"):
        cases = parse_data(fmt, (EXAMPLES / f"data.{fmt}").read_text())
        assert cases == CASES
        assert evaluate(ALGO, JUDGE, cases) == {
            "valid": True,
            "score": 128,
            "scores": [44, 22, 52, 10],
        }
    candidate = """def solve(case):
    points = [(case["w"+s], case[s]) for s in ["a", "b", "c"]]
    costs = []
    for x in range(case["lo"], case["hi"] + 1):
        cost = sum([w * abs(p-x) for w, p in points])
        costs.append((cost, x))
    return min(costs)[1]
"""
    assert evaluate(candidate, JUDGE, CASES) == {
        "valid": True,
        "score": 62,
        "scores": [12, 13, 27, 10],
    }
    changed = parse_data("csv", "a,b,c,wa,wb,wc,lo,hi\n3,8,10,1,2,4,0,10")
    assert evaluate(ALGO, JUDGE, changed)["score"] == 38


def test_isolation_and_feasibility():
    cases = [{"a": [1]}, {"a": [5]}]
    solver = """def solve(case):
    case["a"].append(3)
    return case["a"][0] + len(case["a"])
"""
    judge = """def evaluate(case, result):
    if result <= 5:
        return result - len(case["a"])
    return None
"""
    assert evaluate(solver, judge, cases) == {
        "valid": False,
        "score": None,
        "scores": [2, None],
    }
    assert cases == [{"a": [1]}, {"a": [5]}]


@pytest.mark.parametrize(
    "fmt,data",
    [
        ("json", "[]"),
        ("json", "{}"),
        ("json", "[1e999]"),
        ("json", "[NaN]"),
        ("json", '[{"x":1,"x":2}]'),
        ("json", json.dumps([1] * 21)),
        ("json", '["' + "汉" * 22000 + '"]'),
        ("csv", "x,x\n1,2"),
        ("csv", "x,y\n1"),
        ("csv", "x\n"),
        ("csv", ",y\n1,2"),
        ("xls", "[]"),
    ],
)
def test_bad_inputs(fmt, data):
    with pytest.raises(ValueError):
        parse_data(fmt, data)


@pytest.mark.parametrize(
    "body",
    [
        "import math",
        "return print(1)",
        "return case.items()",
        "return case.__class__",
        "return solve(case)",
        "return lambda: case",
        "while True: pass",
        "return foo(case)",
        "return 2**10",
        "return 0 #" + "汉" * 22000,
    ],
)
def test_static_subset(body):
    with pytest.raises(ValueError):
        validate_source("def solve(case): " + body, "algorithm")


@pytest.mark.parametrize(
    "expr",
    [
        "case['private-key']",
        "[0] * 100000000",
        "list(range(100000000))",
        "'%9999999s' % 1",
        "float('nan')",
        "'x' * 20000",
    ],
)
def test_error_redaction_and_limits(expr):
    with pytest.raises(ValueError) as err:
        evaluate("def solve(case): return " + expr, JUDGE, CASES)
    assert "private-key" not in str(err.value)


@pytest.mark.parametrize("value", ["True", "float('inf')", "'5'", "[1]"])
def test_scores_are_strict(value):
    with pytest.raises(ValueError):
        evaluate(ALGO, "def evaluate(case, result): return " + value, CASES)


def test_numeric_edges():
    with pytest.raises(ValueError, match="总分"):
        evaluate(ALGO, "def evaluate(case, result): return 1e308", CASES)
    with pytest.raises(ValueError, match="整数过长"):
        parse_data("json", "[" + "8" * 5000 + "]")
    assert parse_data("csv", "\ufeffname,x,y\n甲,3.5,-7") == [
        {"name": "甲", "x": 3.5, "y": -7}
    ]


def test_budget_and_nested_values():
    for body in [
        "    for _ in range(1000):\n        for i in range(1000):\n            pass",
        "    xs = [0]\n    for i in range(24):\n        xs = [xs, xs]\n    return xs",
        "    return sum([[1]] * 5, [])",
        "    xs = []\n    xs.append(xs)\n    return xs",
    ]:
        with pytest.raises(ValueError):
            evaluate("def solve(case):\n" + body, JUDGE, CASES)


def test_large_sources_keep_expression_depth_bounded():
    source = "def solve(case):\n    return " + "+".join(["1"] * 140)
    with pytest.raises(ValueError, match="嵌套过深"):
        validate_source(source + "\n#" + "x" * 8192, "algorithm")


def test_local_updates_and_scopes():
    algorithm = """def solve(case):
    rows = [0] * len(case)
    for i, x in enumerate(case):
        if x < 0:
            continue
        rows[i] += x
    i = 10
    active = [rows[i] for i in range(len(rows)) if rows[i]]
    active.sort()
    return {"top": active[::-1], "index": i}
"""
    judge = """def evaluate(case, result):
    a, b = result.get("top")
    return a - b + result["index"]
"""
    assert evaluate(algorithm, judge, [[2, -1, 4]])["score"] == 12


@pytest.mark.parametrize(
    "source",
    [
        "def solve(data): return 1",
        "def solve(case=None): return 1",
        "def solve(case: int): return 1",
        "def solve(case): return {**case}",
        "def solve(case): sum = 1",
        "@decorator\ndef solve(case): return 0",
        "def solve(case): return 1\nprint(1)",
    ],
)
def test_fixed_signature(source):
    with pytest.raises(ValueError):
        validate_source(source, "algorithm")


@pytest.mark.parametrize("suffix", [" ", "\t", "\r\n", "\n\n", "\n \n"])
def test_reject_source_with_noncanonical_endings(suffix):
    with pytest.raises(ValueError, match="行尾"):
        validate_source(ALGO.rstrip() + suffix, "algorithm")


@pytest.mark.parametrize("body", ["break", "continue", "if False:\n        break"])
def test_downloadable_python_must_compile(body):
    with pytest.raises(ValueError, match="语法"):
        validate_source("def solve(case):\n    " + body + "\n    return 1", "algorithm")


@pytest.mark.parametrize(
    "body",
    [
        "return len(enumerate(case))",
        "return zip(case,case)[0]",
        "x = enumerate(case)",
        "return bool(zip(case))",
        "return [enumerate(case)]",
    ],
)
def test_iterators_require_a_direct_consumer(body):
    with pytest.raises(ValueError, match="enumerate"):
        validate_source("def solve(case): " + body, "algorithm")


def test_iterators_keep_native_loop_semantics():
    code = """def solve(case):
    items = [x + y for x,y in zip(case, case)]
    for i, x in enumerate(items):
        if i == 0:
            items.append(2)
        if i == 2:
            return len(list(zip(items, items))) + x
    return 0
"""
    assert (
        evaluate(code, "def evaluate(case, result): return result", [[2, 3]])["score"]
        == 5
    )


@pytest.mark.parametrize("sign", [-1, 1])
def test_safe_integer_scores(sign):
    maximum = sign * (2**53 - 1)
    solver = "def solve(case): return case"
    judge = "def evaluate(case, result): return result"
    assert evaluate(solver, judge, [maximum])["score"] == maximum
    with pytest.raises(ValueError, match="单例"):
        evaluate(solver, judge, [maximum + sign, -sign])
    with pytest.raises(ValueError, match="总分"):
        evaluate(solver, judge, [maximum, sign])
    assert evaluate(solver, judge, [1.25, -0.5])["score"] == 0.75
