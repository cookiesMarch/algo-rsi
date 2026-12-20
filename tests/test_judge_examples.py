"""Evaluate the original judge against explicit outputs on development data."""

import sys
from pathlib import Path

import pytest

from algo_rsi.projects import generated, selftest

mac = pytest.mark.skipif(
    sys.platform != "darwin" or not Path("/usr/bin/sandbox-exec").is_file(),
    reason="judge self-test requires macOS sandbox-exec",
)

CONFIG = {
    "entry": "solver.py:solve",
    "evaluator": "judge.py:evaluate",
    "development": "dev.json",
    "test": "holdout.json",
    "direction": "max",
}
FILES = {
    "solver.py": (
        'LIMIT = 5\ndef solve(payload): raise AssertionError("must use fixture")'
    ),
    "judge.py": """
from pathlib import Path
from solver import LIMIT

def evaluate(run, data):
    assert not Path("holdout.json").exists()
    scores = [run(n) for n in data]
    valid = all(type(x) is int and 0 <= x <= LIMIT for x in scores)
    return dict(valid=valid, score=sum(scores) if valid else None,
                direction="max", metrics={}, feedback="检查类型和边界")
""",
    "dev.json": "[3, 4]",
    "holdout.json": "[9]",
}
POSITIVE = {"name": "正例", "outputs": [3, 4], "score": 7}
NEGATIVE = {"name": "反例", "outputs": [3, 6], "score": None}


@mac
def test_fixed_judge_checks_both_examples_with_only_development_data():
    result = selftest.run(FILES, CONFIG, [POSITIVE, NEGATIVE])
    assert (result["status"], result["execution"]) == ("passed", "passed")
    assert [(row["valid"], row["score"]) for row in result["rows"]] == [
        (True, 7),
        (False, None),
    ]
    assert FILES["solver.py"].startswith("LIMIT = 5")


@mac
@pytest.mark.parametrize("outputs", [[3], [3, 6, 5]])
def test_missing_or_unused_fixture_outputs_are_errors(outputs):
    result = selftest.run(FILES, CONFIG, [NEGATIVE | {"outputs": outputs}])
    assert (result["status"], result["execution"]) == ("error", "failed")
    assert "输出" in result["rows"][0]["feedback"]


@mac
@pytest.mark.parametrize(
    "judge",
    [
        'def evaluate(run, data): raise ValueError("private detail")',
        "def evaluate(run, data): return None",
    ],
)
def test_exception_and_malformed_result_are_not_a_normal_rejection(judge):
    result = selftest.run(FILES | {"judge.py": judge}, CONFIG, [NEGATIVE])
    assert (result["status"], result["execution"]) == ("error", "failed")
    assert "private detail" not in result["rows"][0]["feedback"]


@mac
def test_correct_execution_can_fail_business_assertions():
    result = selftest.run(FILES, CONFIG, [POSITIVE | {"score": 8}, NEGATIVE])
    assert (result["status"], result["execution"]) == ("failed", "passed")
    assert result["rows"][0]["score"] == 7
    result = selftest.run(FILES, CONFIG, [NEGATIVE | {"outputs": [3, 5]}])
    assert (result["status"], result["execution"]) == ("failed", "passed")
    assert result["rows"][0]["valid"] is True


@mac
def test_passing_a_single_example_type_is_incomplete():
    result = selftest.run(FILES, CONFIG, [POSITIVE])
    assert (result["status"], result["execution"]) == ("incomplete", "passed")


def test_empty_tests_remain_unverified_and_timed_tasks_do_not_use_standard_runner(
    monkeypatch,
):
    assert selftest.run(FILES, CONFIG, [])["status"] == "untested"
    monkeypatch.setattr(selftest.timed, "matches", lambda *_: True)
    result = selftest.run(FILES, CONFIG, [POSITIVE])
    assert (result["status"], result["execution"]) == ("unavailable", "not-run")


@pytest.mark.parametrize(
    "examples",
    [
        {},
        [POSITIVE | {"score": True}],
        [POSITIVE | {"outputs": [float("inf")]}],
        [POSITIVE | {"outputs": []}],
        [POSITIVE, POSITIVE],
    ],
)
def test_rejects_malformed_examples_before_running_judge(examples):
    with pytest.raises(ValueError):
        selftest.run(FILES, CONFIG, examples)


def test_development_must_not_select_the_test_data():
    with pytest.raises(ValueError, match="独立测试集"):
        selftest.run(FILES, CONFIG | {"development": "holdout.json"}, [POSITIVE])


@mac
@pytest.mark.parametrize(
    ("condition", "score", "expected"),
    [
        ("1 / result > 0", "result", "error"),
        ("True", "1 / result", "error"),
        ("result > 0", "result", "passed"),
    ],
)
def test_generated_rule_failure_is_not_a_rejection(condition, score, expected):
    files = FILES | {
        generated.FILENAME: generated.compose(
            f"def feasible(case, result): return {condition}",
            f"def score(case, result): return {score}",
            "max",
        ),
        "dev.json": '[{"x": 1}]',
    }
    report = selftest.run(
        files,
        CONFIG | {"evaluator": generated.ENTRY},
        [POSITIVE | {"outputs": [1], "score": 1}, NEGATIVE | {"outputs": [0]}],
    )
    assert report["rows"][1]["status"] == report["status"] == expected
    assert report["execution"] == ("failed" if expected == "error" else "passed")
