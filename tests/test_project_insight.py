"""No registered scenario or model required for a local project summary."""

import json
import sys

import pytest

from algo_rsi.definition import Draft
from algo_rsi.knowledge import summarize
from algo_rsi.projects import scope, task


def project(tmp_path):
    files = {
        "app.py": """from picking import choose as select

def dispatch(payload):
    \"\"\"从候选项中选择一件。\"\"\"
    return select(payload['items'])
""",
        "picking.py": """from features import priority
import unrelated

def choose(items):
    return min(items, key=priority)

def unused(x):
    return unrelated.read(x)
""",
        "features.py": "def priority(item): return item['delay']",
        "unrelated.py": "# NOT_FOR_CONTEXT",
        "grader.py": """from measures import summarize as assess
def grade(run, batch):
    result = assess(run(batch), batch)
    return result
""",
        "measures.py": """def summarize(item, batch):
    if item not in batch['items']:
        return dict(valid=False, score=None, direction='max', feedback='必须是候选项', metrics={})
    return dict(valid=True, score=item['gain'] - item['fee'], direction='max', metrics={'units': 1}, feedback='已检查')
""",
        "cases.json": '{"items":[{"id":"PRIVATE_ROW","fee":1,"gain":10,"delay":2}]}',
        "secret.json": '{"items":[{"id":"PRIVATE_TEST","delay":7,"fee":5,"gain":11}]}',
        "rsi.json": json.dumps(
            {
                "entry": "app.py:dispatch",
                "evaluator": "grader.py:grade",
                "development": "cases.json",
                "test": "secret.json",
                "direction": "max",
                "targets": ["picking.py#function:choose"],
            }
        ),
    }
    for name, text in files.items():
        (tmp_path / name).write_text(text)
    files = scope.directory(tmp_path)
    return files, scope.inspect(files)["config"]


def test_reachable_functions_and_score_delegation(tmp_path):
    files, cfg = project(tmp_path)
    rows = [json.loads(files["cases.json"])]
    info = summarize(
        files, cfg, {"score": 9, "metrics": {"units": 1}}, development=rows
    )
    facts = "\n".join(f"{f['source']} {f['text']}" for f in info["facts"])
    assert "dispatch" in facts and "choose" in facts and "priority" in facts
    assert "min(items" in facts and "delay" in facts
    assert "measures.py" in facts and "必须是候选项" in facts
    assert "item['gain'] - item['fee']" in facts
    assert "cases.json" in facts and "items" in facts and "units" in facts
    assert not info["questions"]
    assert info["description"] == "从候选项中选择一件。"
    assert "最大化" in info["goal"] and "assess(" not in info["goal"]
    assert not info["soft"]
    assert not any(
        token in json.dumps(info)
        for token in ("PRIVATE_ROW", "PRIVATE_TEST", "NOT_FOR_CONTEXT")
    )
    assert "secret.json" not in json.dumps(info)
    assert {"app.py", "features.py", "picking.py", "grader.py", "measures.py"} <= info[
        "sources"
    ].keys()


def test_conflicting_direction_recommends_the_actual_judge(tmp_path):
    files, cfg = project(tmp_path)
    info = summarize(files, cfg | {"direction": "min", "goal": "用户输入目标"})
    assert info["goal"] == "用户输入目标" and len(info["questions"]) == 1
    assert info["questions"][0]["options"][0] == "最大化"
    assert any(f["kind"] == "conflict" and "最大化" in f["text"] for f in info["facts"])


def test_development_fact_contains_structure_without_values():
    info = summarize(
        {},
        {"development": "orders.csv"},
        development=[
            {"start": "PRIVATE_FIELD", "cost": 1223987, "token": "HIDDEN"},
            {"start": 5, "cost": 2},
        ],
    )
    facts = "\n".join(f["text"] for f in info["facts"])
    assert "cost" in facts and "start" in facts and "2 " in facts
    assert not any(v in facts for v in ["PRIVATE_FIELD", "1223987", "HIDDEN", "token"])
    assert not info["sources"]


@pytest.mark.skipif(sys.platform != "darwin", reason="macOS project runner")
def test_unregistered_project_can_use_the_local_draft_and_run(tmp_path):
    files, cfg = project(tmp_path)
    draft = Draft.prepare({"files": files, "config": cfg})
    info = draft.info
    assert not info["questions"]
    assert any(
        "cases.json" in fact["source"] and "items" in fact["text"]
        for fact in info["facts"]
    )
    definition = {k: info[k] for k in ("description", "goal", "constraints")}
    definition.update(direction=cfg["direction"], targets=cfg["targets"])
    body = {
        "read": [],
        "mode": "chat",
        "sample": False,
        "action": "reuse",
        "soft": info["soft"],
    }
    context = draft.context(definition, body, {})
    assert not context["sources"] and "sample" not in context
    assert set(context["regions"]) == set(cfg["targets"])
    assert "PRIVATE_TEST" not in json.dumps(info)
    for clue in ("PRIVATE_ROW", "PRIVATE_TEST", "item['gain']", "必须是候选项"):
        assert clue not in json.dumps([context, definition], ensure_ascii=False)
    applied = draft.local(
        body
        | {"definition": definition, "checker": "", "evaluator": "", "confirmed": True}
    )
    measured = task.score(applied["files"], applied["config"])
    assert measured["valid"] and measured["score"] == 9
    assert applied["config"]["targets"] == ["picking.py#function:choose"]


def test_plain_files_without_project_manifest_reuse_preference_and_known_goal():
    files = {
        "algorithm.py": "def solve(batch): return sorted(batch)",
        "evaluator.py": "def evaluate(case, result): return len(result)",
    }
    info = summarize(files, {"direction": "min", "soft": "减少波动"})
    assert info["soft"] == "减少波动"
    assert "len(result)" in info["goal"]
    assert info["description"] and not info["questions"]
    assert any("sorted(batch)" in f["text"] for f in info["facts"])
    assert any(
        f["kind"] == "inference" and f["text"] == info["description"]
        for f in info["facts"]
    )
