"""Exercise local extraction without calling a model, solver, or evaluator."""

import json
from pathlib import Path

import pytest

from algo_rsi.knowledge import summarize
from algo_rsi.projects import scope

ROOT = Path(__file__).resolve().parents[1]


def test_one_selected_block_does_not_narrow_the_experiment():
    files = scope.directory(ROOT / "examples/projects/vrptw")
    form = scope.inspect(files)["config"]
    form.update(description="", goal="", targets=["solver.py#block:next_stop"])
    summary = summarize(files, form)
    assert summary["questions"] == []
    assert set(summary["sources"]) == {
        "solver.py",
        "travel.py",
        "judge.py",
        "README.md",
        "rsi.json",
    }
    assert "def solve" in summary["sources"]["solver.py"]
    assert "test.json" not in summary["sources"]["rsi.json"]
    facts = " ".join(row["text"] for row in summary["facts"])
    for term in (
        "list[list[int]]",
        "从 0 开始",
        "容量",
        "时间窗",
        "等待",
        "回仓",
        "漏送",
        "距离",
        "50 * vehicles + distance",
    ):
        assert term in facts
    assert "vehicles" not in summary["constraints"]
    assert summary["guards"] == {"vehicles": "min"}
    assert "固定成本" in summary["goal"]
    assert not form["description"] and not form["goal"]


@pytest.mark.parametrize("example", ["inventory", "forecast"])
def test_other_tasks_use_the_same_fallback(example):
    files = scope.directory(ROOT / "examples/projects" / example)
    cfg = scope.inspect(files)["config"]
    summary = summarize(files, cfg | {"description": "", "goal": ""})
    assert summary["goal"] == cfg["goal"]
    assert summary["description"] == cfg["description"]
    assert summary["guards"] == cfg["guards"]
    assert not summary["questions"]


def test_dual_files_recover_objective_and_constraints():
    files = {
        name: (ROOT / "docs/final-demo/examples" / name).read_text()
        for name in ("algorithm.py", "evaluator.py")
    }
    out = summarize(files, {"description": "自定义选址", "direction": "min"})
    assert out["description"] == "自定义选址"
    assert "abs(" in out["goal"] and "lo" in out["constraints"]
    assert out["questions"] == []


def test_form_wins_and_conflict_is_identified():
    files = scope.directory(ROOT / "examples/projects/vrptw")
    cfg = scope.inspect(files)["config"]
    out = summarize(
        files,
        cfg
        | {
            "description": "手动说明",
            "direction": "max",
            "goal": "手动目标",
            "soft": "手动偏好",
        },
    )
    assert out["description"] == "手动说明" and out["goal"] == "手动目标"
    assert out["soft"] == "手动偏好"
    assert any(f["kind"] == "conflict" for f in out["facts"])
    assert 0 < len(out["questions"]) <= 2
    assert out["questions"][0]["options"]


def test_only_read_reachable_code_and_safe_baseline_fields():
    files = {
        "rsi.json": json.dumps(
            {"description": "自制数据", "key": "DO_NOT_SHARE", "test": "private.csv"}
        ),
        "src/pkg/main.py": "from .helper import cost\nimport unused\nraise RuntimeError('must not execute')\ndef go(x): return cost(x)",
        "src/pkg/helper.py": "from .nested import rate\ndef cost(x):return rate(x)",
        "src/pkg/nested.py": "def rate(x):return x+2",
        "unused.py": "DO_NOT_SHARE",
        "private.csv": "DO_NOT_SHARE",
        "data.json": "DO_NOT_SHARE",
        "unrelated.txt": "DO_NOT_SHARE",
        ".env": "DO_NOT_SHARE",
    }

    class Guarded(dict):
        def __getitem__(self, key):
            assert super().__getitem__(key) != "DO_NOT_SHARE"
            return super().__getitem__(key)

        def get(self, key, default=None):
            return super().get(key, default) if key not in self else self[key]

    cfg = {
        "entry": "src/pkg/main.py:go",
        "development": "data.json",
        "direction": "min",
    }
    out = summarize(
        Guarded(files),
        cfg,
        {
            "score": 23,
            "artifacts": {"data": "DO_NOT_SHARE"},
            "feedback": "DO_NOT_SHARE",
        },
    )
    assert set(out["sources"]) == {
        "rsi.json",
        "src/pkg/main.py",
        "src/pkg/helper.py",
        "src/pkg/nested.py",
    }
    assert "DO_NOT_SHARE" not in json.dumps(out)
    assert any("23" in f["text"] for f in out["facts"])
    assert 0 < len(out["questions"]) <= 2


def test_invalid_references_are_not_read_and_outputs_are_bounded():
    files = {
        "bad.py": "def solve(:",
        "README.md": "x" * 30000,
        "raw.json": "DO_NOT_SHARE",
        "config.py": "token='DO_NOT_SHARE'",
    }
    out = summarize(
        files,
        {
            "entry": "bad.py:solve",
            "evaluator": "raw.json:evaluate",
            "test": "config.py",
        },
    )
    assert "DO_NOT_SHARE" not in json.dumps(out)
    assert len(out["sources"]["README.md"]) <= 24576
    assert 0 < len(out["questions"]) <= 2
    assert any(f["kind"] == "conflict" for f in out["facts"])


def test_delegated_judge_preserves_generated_objective_without_evaluating():
    files = {
        "algorithm.py": "def solve(case): return case",
        "evaluator.py": """def evaluate(run, case):
    return replay(case, run(case))

def replay(case, x):
    if x < 0:
        return invalid("必须为非负数")
    return dict(valid=True, score=2 * x, direction='min')""",
    }
    out = summarize(files, {"direction": "min"})
    assert "必须为非负数" in out["constraints"] and "2 * x" in out["goal"]
    assert not out["questions"]


def test_do_not_include_credentials_or_config_values_outside_selected_fields():
    files = {
        "algorithm.py": "def solve(x): return x",
        "evaluator.py": "password='DO_NOT_SHARE'\ndef evaluate(x,y): return y",
        "README.md": "api_key='DO_NOT_SHARE'",
        "rsi.json": json.dumps(
            {"guards": {"waste": "min"}, "irrelevant": "DO_NOT_SHARE"}
        ),
    }
    out = summarize(files, {"direction": "max"})
    assert out["guards"] == {"waste": "min"}
    assert json.loads(out["sources"]["rsi.json"])["guards"] == out["guards"]
    assert "DO_NOT_SHARE" not in json.dumps(out)


def test_local_descriptions_are_authoritative_and_conflicts_stay_visible():
    files = {
        "rsi.json": '{"direction":"min","description":"old","guards":{"waste":"min"}}'
    }
    summary = summarize(
        files,
        {
            "direction": "max",
            "description": "new",
            "goal": "custom",
            "constraints": "user",
            "guards": {},
        },
    )
    assert summary["description"] == "new" and summary["constraints"] == "user"
    assert summary["guards"] == {}
    assert any(row["kind"] == "conflict" for row in summary["facts"])


def test_dependencies_of_unrelated_helpers_are_excluded():
    files = {
        "algorithm.py": "import hidden\ndef unrelated(): return hidden.x\ndef solve(case):return case",
        "hidden.py": "x = 'DO_NOT_SHARE'",
    }
    assert "hidden.py" not in summarize(files, {})["sources"]


def test_replay_score_uses_distance_not_failure_messages():
    files = scope.directory(ROOT / "examples/projects/gh400")
    out = summarize(files, scope.inspect(files)["config"])
    assert not out["soft"]
    formula = [
        fact["text"] for fact in out["facts"] if fact["text"].startswith("评分表达式")
    ]
    assert (
        len(formula) == 1
        and "invalid" not in formula[0]
        and "distance / 10" in formula[0]
    )
    assert "回仓" in out["constraints"]


def test_generated_judge_reports_user_rules_not_wrapper_error_returns():
    from algo_rsi.projects import generated

    files = {
        "algorithm.py": "def solve(x):return 1",
        "assistant_judge.py": generated.compose(
            "def feasible(case,result):return result>0",
            "def score(case,result):return result*2",
            "min",
        ),
    }
    out = summarize(
        files,
        {
            "evaluator": "assistant_judge.py:evaluate",
            "direction": "min",
            "description": "选址",
        },
    )
    assert "result > 0" in out["constraints"]
    assert "result * 2" in out["goal"] and not out["questions"]


def test_no_inference_about_behavior_of_unknown_checks():
    files = {"evaluator.py": "def evaluate(case,result): return 5"}
    out = summarize(
        files,
        {"direction": "min", "constraints": "手动输入", "guards": {"count": "max"}},
    )
    assert out["constraints"] == "手动输入"
    assert out["guards"] == {"count": "max"}


def test_extra_file_rule_preserved_separately_from_scoring():
    from algo_rsi.custom.runtime import CHECK_MARKER

    files = {
        "evaluator.py": "def evaluate(case, result): return result * 4"
        + CHECK_MARKER
        + "def feasible(case, result): return result < 3"
    }
    out = summarize(
        files,
        {
            "direction": "min",
            "entry": "algorithm.py:solve",
            "evaluator": "evaluator.py:evaluate",
        },
    )
    assert "result < 3" in out["constraints"]
    assert "result * 4" in out["goal"]


def test_no_stale_judge_when_user_clears_selection():
    files = {
        "evaluator.py": "def evaluate(case, result): return result * 4",
        "rsi.json": '{"evaluator":"evaluator.py:evaluate"}',
    }
    out = summarize(files, {"evaluator": "", "direction": "min"})
    assert "evaluator.py" not in out["sources"]
    assert not out["goal"]
