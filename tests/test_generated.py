"""Exercise both authoring checks and real execution in the project sandbox."""

import sys
from pathlib import Path

import pytest

from algo_rsi.projects import generated, runner

mac = pytest.mark.skipif(
    sys.platform != "darwin" or not Path("/usr/bin/sandbox-exec").is_file(),
    reason="project runner requires macOS sandbox-exec",
)
CHECKER = "def feasible(case, result) -> bool:\n    return result >= 0\n"
SCORER = "def score(case, result):\n    return result"
SOLVER = "def solve(case):\n    return case['x']\n"


def evaluate(checker=CHECKER, scorer=SCORER, data='[{"x":1},{"x":2}]', fmt="json"):
    name = "dev." + fmt
    files = {
        "solve.py": SOLVER,
        "assistant_judge.py": generated.compose(checker, scorer, "max"),
        name: data,
    }
    return runner.evaluate(
        files, "solve.py:solve", "assistant_judge.py:evaluate", name, "max"
    )


def test_recover_rules_and_pin_wrapper():
    for direction in ("min", "max"):
        parts = CHECKER.replace("\n", "\r\n"), SCORER, direction
        source = generated.compose(*parts)
        assert generated.split(source) == parts
        for altered in [
            source + "\n",
            source.replace("def evaluate(", "def bypass("),
            "",
        ]:
            with pytest.raises(ValueError):
                generated.split(altered)
    with pytest.raises(ValueError):
        generated.compose(CHECKER, SCORER, "sum")


def test_bind_entry_points_and_direction():
    files = {"assistant_judge.py": generated.compose(CHECKER, SCORER, "min")}
    config = {
        "direction": "min",
        "targets": ["solver.py#module"],
        "entry": "solver.py:solve",
        "evaluator": "assistant_judge.py:evaluate",
    }
    generated.validate(files, config)
    generated.validate({}, {})
    for change in [
        {"direction": "max"},
        {"evaluator": "assistant_judge.py:score"},
        {"evaluator": "other.py:evaluate"},
        {"entry": "assistant_judge.py:feasible"},
        {"targets": ["assistant_judge.py#function:score"]},
        {"targets": ["assistant_judge.py#module"]},
    ]:
        with pytest.raises(ValueError):
            generated.validate(files, config | change)


@pytest.mark.parametrize(
    "checker",
    [
        "import math\n" + CHECKER,
        CHECKER + "x = 3\n",
        "@staticmethod\n" + CHECKER,
        CHECKER.replace("result)", "result=0)"),
        CHECKER.replace("case,", "case: print(3),"),
        CHECKER.replace("case,", "item,"),
        CHECKER.replace("feasible", "verify"),
        CHECKER.replace("def feasible", "async def feasible"),
        CHECKER.replace("return", "global score\n    return"),
        CHECKER.replace("return", "import os\n    return"),
        CHECKER.replace("return", "from .math import floor\n    return"),
        CHECKER.replace("return", "eval('')\n    return"),
        CHECKER + "#" + "数" * 5462,
    ],
)
def test_reject_extra_code_and_unsafe_signatures(checker):
    with pytest.raises(ValueError):
        generated.compose(checker, SCORER, "min")


@mac
def test_json_aggregation_and_single_object():
    summary = evaluate()
    assert summary["direction"] == "max" and summary["valid"]
    assert summary["score"] == 3 and summary["metrics"]["cases"] == 2
    assert summary["artifacts"]["scores"] == [1, 2]
    proof = summary["artifacts"]["feasibility"]
    assert proof["checked"] and proof["passed"] and "用户规则" in proof["checks"][0]
    assert evaluate(data='{"x":4}')["score"] == 4


@mac
def test_separate_deep_copies_and_local_standard_library():
    checker = """def feasible(case, result):
    case["x"][0] = 111
    result.append(123)
    return True"""
    scorer = """def score(case, result):
    from math import fsum
    return fsum(result) + case["x"][0]"""
    assert evaluate(checker, scorer, '{"x":[1,2]}')["score"] == 4


@mac
def test_csv_is_not_coerced():
    checker = (
        "def feasible(case, result): return type(result) is str and len(result)==3"
    )
    scorer = "def score(case, result): return int(result)"
    assert evaluate(checker, scorer, "x\n001\n008\n", "csv")["score"] == 9


@mac
def test_infeasible_result_does_not_reach_score():
    scorer = "def score(case, result): return 1/(1+result)"
    invalid = evaluate(scorer=scorer, data='[{"x":1},{"x":-1}]')
    assert invalid["valid"] is False and invalid["score"] is None
    assert "第 2 例" in invalid["feedback"] and "用户规则" in invalid["feedback"]
    assert not invalid["artifacts"]["feasibility"]["passed"]


@mac
@pytest.mark.parametrize(
    "check,score",
    [
        ("1", "1"),
        ("1/0", "0"),
        ("True", "1/0"),
        ("True", "True"),
        ("True", "float('inf')"),
        ("True", "float('nan')"),
        ("True", "1e308"),
        ("True", "2**53"),
    ],
)
def test_reject_bad_results_and_sum_overflow(check, score):
    out = evaluate(
        "def feasible(case, result): return " + check,
        "def score(case, result): return " + score,
    )
    assert not out["valid"] and out["score"] is None
    assert "例" in out["feedback"] and not out["artifacts"]["feasibility"]["passed"]


@mac
@pytest.mark.parametrize("data", ["[]", "null", "12"])
def test_no_success_for_non_cases(data):
    assert not evaluate(data=data)["valid"]


def test_unrelated_module_name_preserves_existing_projects():
    generated.validate({generated.FILENAME: "def helper(): return 1"}, {})


def test_failed_feasibility_cannot_be_ranked():
    value = {
        "direction": "min",
        "valid": True,
        "score": 0,
        "feedback": "",
        "metrics": {},
        "artifacts": {"feasibility": {"checked": True, "passed": False}},
    }
    with pytest.raises(ValueError, match="可行"):
        runner._result(value, "min")
