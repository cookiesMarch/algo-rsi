"""Trusted local project evaluation, including the real macOS process boundary."""

import sys
from pathlib import Path

import pytest

from algo_rsi.projects import runner

mac = pytest.mark.skipif(
    sys.platform != "darwin" or not Path("/usr/bin/sandbox-exec").is_file(),
    reason="project runner requires macOS sandbox-exec",
)


@mac
def test_evaluator_controls_aggregation_with_frozen_imports():
    original = {
        "app/__init__.py": "",
        "app/helper.py": "FACTOR = 2",
        "app/model.py": """
from .helper import FACTOR
def forecast(request):
    print("training")
    return request["series"][-1] * FACTOR
""",
        "judge/score.py": """
from app.helper import FACTOR
from statistics import mean
def validate(run, data):
    values = data["series"]
    predictions = [run({"series": values[:i]}) for i in (1, 2)]
    errors = [abs(x - y) for x, y in zip(predictions, values[1:])]
    return dict(valid=True, score=mean(errors), direction="min",
                metrics={"fixed": FACTOR}, feedback="滚动误差",
                artifacts={"predictions": predictions})
""",
        "dev.json": '{"series": [1, 3, 10]}',
    }
    result = runner.evaluate(
        {**original, "app/helper.py": "FACTOR = 3"},
        "app/model.py:forecast",
        "judge/score.py:validate",
        "dev.json",
        "min",
        pristine=original,
    )
    assert result == {
        "valid": True,
        "score": 0.5,
        "direction": "min",
        "metrics": {"fixed": 2},
        "feedback": "滚动误差",
        "artifacts": {"predictions": [3, 9]},
    }


SOLVER = "def solve(payload): return payload"
JUDGE = """
def evaluate(run, data):
    return dict(valid=True, score=run(data), direction="max",
                metrics={}, feedback="完成")
"""


def score(solver=SOLVER, judge=JUDGE, name="dev.json", text="10", **kwargs):
    return runner.evaluate(
        {"solver.py": solver, "judge.py": judge, name: text},
        "solver.py:solve",
        "judge.py:evaluate",
        name,
        "max",
        **kwargs,
    )


@mac
def test_csv_rows_keep_string_ids_and_each_call_starts_fresh():
    solver = """
count = 0
def solve(row):
    global count
    count += 1
    return [row["id"], int(row["n"]), count]
"""
    judge = """
def evaluate(run, data):
    values = [run(row) for row in data]
    return dict(valid=True, score=max(row[1] for row in values), direction="max",
                metrics={}, feedback="完成", artifacts={"values": values})
"""
    result = score(solver, judge, "input.CSV", "\ufeffid,n\r\n001,9\r\n002,3\r\n")
    assert result["score"] == 9
    assert result["artifacts"]["values"] == [["001", 9, 1], ["002", 3, 1]]


@mac
def test_judge_can_report_invalid_without_fake_score():
    result = score(judge=JUDGE.replace("True, score=run(data)", "False, score=None"))
    assert result["valid"] is False
    assert result["score"] is None


@mac
@pytest.mark.parametrize(
    "bad_result",
    [
        'dict(valid=True, score=1, direction="min", metrics={}, feedback="")',
        'dict(valid=True, score=True, direction="max", metrics={}, feedback="")',
        'dict(valid=False, score=0, direction="max", metrics={}, feedback="")',
        'dict(valid=True, score=1, direction="max", metrics={"a":[]}, feedback="")',
        'dict(valid=True, score=1, direction="max", metrics={}, feedback="x"*513)',
        'dict(valid=True, score=1, direction="max", metrics={}, feedback="", artifacts=[])',
    ],
)
def test_result_contract_is_enforced_in_host(bad_result):
    with pytest.raises(ValueError):
        score(judge="def evaluate(run, data): return " + bad_result)


@mac
@pytest.mark.parametrize(
    "name,text",
    [
        ("dev.json", '{"k":1,"k":2}'),
        ("dev.json", "1e2000"),
        ("dev.json", "["),
        ("dev.csv", "n,n\n1,2"),
        ("dev.csv", "n,m\n1"),
        ("dev.csv", "n\n"),
    ],
)
def test_data_errors_have_a_safe_message(name, text):
    with pytest.raises(ValueError, match="数据格式错误"):
        score(name=name, text=text)


@mac
def test_source_and_selected_data_are_bound_to_original():
    original = {"solver.py": SOLVER, "judge.py": JUDGE, "dev.json": "10"}
    with pytest.raises(ValueError, match="评测器"):
        score(judge=JUDGE + "\n", pristine=original)
    with pytest.raises(ValueError, match="数据"):
        score(text="11", pristine=original)


@mac
def test_only_payload_and_solver_sources_visible_to_candidate(monkeypatch):
    monkeypatch.setenv("RSI_PROJECT_SENTINEL", "hidden")
    result = score(
        solver="""
from pathlib import Path
import os
def solve(payload):
    assert set(os.listdir(".")) == {"solver.py"}
    assert "RSI_PROJECT_SENTINEL" not in os.environ
    for path in (Path.cwd().parent / "judge" / "judge.py", Path("dev.json")):
        try:
            path.read_text()
        except OSError:
            continue
        raise AssertionError
    return payload
""",
    )
    assert result["score"] == 10


@mac
@pytest.mark.parametrize(
    "action",
    [
        'open("solver.py","w")',
        'open("judge.py","w")',
        'open("new.txt","w")',
        '__import__("subprocess").run(["/usr/bin/true"])',
        '__import__("subprocess").run([__import__("sys").executable, "-I", "-S", "-c", "pass"])',
        f"open({str(Path(__file__).resolve())!r}).read()",
        '__import__("socket").socket().bind(("127.0.0.1", 0))',
    ],
)
def test_project_processes_are_read_only_and_cannot_run_commands_or_listen(action):
    with pytest.raises(ValueError):
        score(solver=f"def solve(payload): {action}; return payload")
    with pytest.raises(ValueError):
        score(judge=JUDGE.replace("return dict(", action + "\n    return dict("))


@mac
def test_failing_or_oversized_solver_never_produces_a_score():
    for source in (
        'def solve(payload): raise ValueError("private path")',
        'def solve(payload): return float("nan")',
        'def solve(payload): return "!" * (2**20)',
    ):
        with pytest.raises(ValueError) as error:
            score(solver=source)
        assert "private path" not in str(error.value)
        assert "/private/" not in str(error.value)


@mac
def test_slow_solver_stopped_by_wall_clock(monkeypatch):
    monkeypatch.setattr(runner, "_SOLVE_SECONDS", 0.1)
    with pytest.raises(ValueError, match="超时"):
        score(solver="import time\ndef solve(payload): time.sleep(1); return payload")


def test_no_sandbox_means_no_evaluation(monkeypatch):
    monkeypatch.setattr(runner, "_SANDBOX", "/missing/sandbox-exec")
    with pytest.raises(ValueError, match="sandbox-exec"):
        score()


@mac
def test_evaluation_caps_repeated_run_calls(monkeypatch):
    monkeypatch.setattr(runner, "_MAX_RUNS", 1)
    judge = JUDGE.replace("score=run(data)", "score=run(data) + run(data)")
    with pytest.raises(ValueError, match="最多调用 1 次"):
        score(judge=judge)


@mac
def test_parent_enforces_resident_memory_budget(monkeypatch):
    monkeypatch.setattr(runner, "_RSS_MIB", 1)
    with pytest.raises(ValueError, match="内存超过"):
        score()


@mac
def test_src_layout_and_large_payload_across_project_boundary():
    files = {
        "src/models/predict.py": "from models.features import extract\ndef solve(x): return extract(x)",
        "src/models/features.py": "def extract(x): return len(x)",
        "judge.py": JUDGE,
        "dev.json": '"' + "a" * 131072 + '"',
    }
    result = runner.evaluate(
        files, "src/models/predict.py:solve", "judge.py:evaluate", "dev.json", "max"
    )
    assert result["score"] == 131072


@mac
def test_duplicate_wire_keys_cannot_silently_change_the_answer():
    solver = 'def solve(payload): return {1: 0, "1": 7}'
    judge = JUDGE.replace("score=run(data)", 'score=run(data)["1"]')
    with pytest.raises(ValueError, match="JSON"):
        score(solver, judge)


@mac
def test_replays_seeded_randomness_and_hash_order():
    solver = """
import random
def solve(payload):
    return [hash("item") % 1000000000, random.random()]
"""
    judge = """
def evaluate(run, data):
    result = run(data)
    return dict(valid=True, score=result[0], direction="max",
                metrics={"random": result[1]}, feedback="")
"""
    assert score(solver, judge) == score(solver, judge)


@mac
def test_positive_result_requires_actual_execution():
    with pytest.raises(ValueError, match="run"):
        score(judge=JUDGE.replace("score=run(data)", "score=1"))


def test_runtime_score_direction_conflict_identifies_actual_mode():
    value = {
        "valid": True,
        "score": 1,
        "direction": "max",
        "metrics": {},
        "feedback": "",
    }
    with pytest.raises(ValueError, match="评测器实际返回的主分方向为 max"):
        runner._result(value, "min")
    assert runner._result(value, "max")["score"] == 1
