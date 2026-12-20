"""Local hints must not substitute for a trace of the evaluated program."""

from pathlib import Path

import pytest

from algo_rsi import checks

ROOT = Path(__file__).resolve().parents[1]
ENTRY = "evaluator.py:evaluate"
EXAMPLE = (ROOT / "docs/final-demo/examples/evaluator.py").read_text()


def inspect_upload(source):
    return checks.analyze({"evaluator.py": source}, ENTRY, upload=True)


def test_weighted_site_rules_are_located_on_rejecting_lines():
    result = inspect_upload(EXAMPLE)
    assert result["state"] == "recognized"
    integer, bounds = result["rules"]
    assert [integer["line"], bounds["line"]] == [2, 4]
    assert "整数" in integer["label"] and "bool" in integer["label"]
    assert "上下界" in bounds["label"]
    assert "lo" in bounds["code"] and "hi" in bounds["code"]
    assert integer["source"] == bounds["source"] == "evaluator.py"
    assert "通过" not in result["note"]


@pytest.mark.parametrize(
    "body",
    [
        "if case['enabled']:\n        if result < 0: return None\n    return result",
        "if result < 0: return 0\n    if result > 3: return None\n    return 1",
        "if result < 0: return None\n    else: return 1",
        "if result < 0: return None\n    return 1 if case else None",
        "if not case['ok']: return None\n    return 1",
        "result = 3\n    if result < 0: return None\n    return 1",
        "if result != result: return None\n    return 1",
        "if result < 0 and False: return None\n    return 1",
        "if result < 0: return None\n    return None",
        "return result if abs(result) < 10 else None",
        "return None",
    ],
)
def test_ambiguous_or_conditional_rule_is_never_trusted(body):
    report = inspect_upload("def evaluate(case, result):\n    " + body)
    assert report["state"] == "review"


def test_simple_user_bounds_are_not_tied_to_the_example():
    report = inspect_upload(
        "def evaluate(case, result):\n"
        "    if result < 0: return None\n"
        "    if result > case['capacity']: return None\n"
        "    return -result"
    )
    assert report["state"] == "recognized"
    assert [item["line"] for item in report["rules"]] == [2, 3]
    assert "capacity" in report["rules"][1]["code"]


def test_scoring_or_unused_validator_is_not_a_check():
    source = """
def feasible(x):
    return x > 0

def evaluate(run, data):
    x = run(data)
    return {"valid": True, "score": abs(x)}
"""
    assert checks.analyze({"evaluator.py": source}, ENTRY)["state"] == "missing"
    assert (
        inspect_upload("def evaluate(case, result): return result + 1")["state"]
        == "missing"
    )


@pytest.mark.parametrize(
    ("binding", "call", "path"),
    [
        ("from .rules import accepts as ok", "ok", "pkg/rules.py"),
        ("import pkg.rules as r", "r.accepts", "pkg/rules.py"),
        ("from pkg import rules", "rules.accepts", "pkg/rules.py"),
        ("", "accepts", "pkg/judge.py"),
    ],
)
def test_follow_local_and_imported_predicates_without_running_modules(
    binding, call, path
):
    files = {
        "pkg/judge.py": f"""
{binding}
def evaluate(run, data):
    x = run(data)
    if not {call}(x):
        return invalid("容量不足")
    return {{"valid": True, "score": x}}
"""
    }
    files[path] = (
        files.get(path, "")
        + """
raise RuntimeError("This must never execute")
def accepts(x):
    return 0 <= x <= 5
"""
    )
    report = checks.analyze(files, "pkg/judge.py:evaluate")
    assert report["state"] == "review"
    assert any("容量不足" in rule["label"] for rule in report["rules"])
    assert any(
        rule["source"] == path and "0 <= x <= 5" in rule["code"]
        for rule in report["rules"]
    )


def test_project_notes_are_not_runtime_evidence():
    for name, term in (("vrptw", "车辆超载"), ("inventory", "整数")):
        judge = (ROOT / f"examples/projects/{name}/judge.py").read_text()
        info = checks.analyze({"judge.py": judge}, "judge.py:evaluate")
        assert info["state"] == "review"
        assert any(term in item["label"] for item in info["rules"])


def test_follow_called_nested_assertion_but_not_unused_helpers():
    source = """
def evaluate(run, data):
    def constrain(x):
        assert x >= 0, "不能为负数"
    def unused(x):
        assert x <= 60
    result = run(data)
    constrain(result)
    return dict(valid=True, score=result)
"""
    report = checks.analyze({"evaluator.py": source}, ENTRY)
    assert report["state"] == "review"
    assert [rule["label"] for rule in report["rules"]] == ["不能为负数"]


def test_ignore_unsafe_inputs_and_bound_recursive_walk():
    class OnlyPython(dict):
        def __getitem__(self, path):
            assert path == "judge.py"
            return super().__getitem__(path)

        def get(self, path, default=None):
            assert path == "judge.py"
            return super().get(path, default)

    files = OnlyPython(
        {
            "judge.py": """
from tests import secret
def feasible(x):
    return feasible(x) and secret(x)
def evaluate(run, data):
    if not feasible(data):
        return None
    return run(data)
""",
            "tests.py": "def secret(x): return True",
            "test.json": "[]",
        }
    )
    assert checks.analyze(files, "judge.py:evaluate")["state"] == "review"
    assert not checks.analyze(files, "test.json:evaluate")["rules"]
    assert not checks.analyze(files, "../judge.py:evaluate")["rules"]
    assert inspect_upload("def !")["state"] == "review"
