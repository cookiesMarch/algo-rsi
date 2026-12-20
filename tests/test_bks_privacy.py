import json
from pathlib import Path

import pytest

from algo_rsi.custom.strategy import PRESETS
from algo_rsi.definition import Draft
from algo_rsi.projects import frozen, scope, search, task

FILES = {
    "solver.py": "def solve(payload):\n    return payload\n",
    "judge.py": (
        "from reference import BKS\n"
        "def evaluate(run, data):\n"
        "    value = run(data)\n"
        '    return {"valid": True, "score": value, "direction": "min",\n'
        '            "metrics": {"bks": BKS, "signedGapPct": 44.67325, "work": 1}}\n'
    ),
    "reference.py": "BKS = 928.435173\n",
    "dev.json": "12",
}
CONFIG = {
    "title": "参考指标隔离",
    "description": "选择一个数字",
    "goal": "最小化结果",
    "entry": "solver.py:solve",
    "evaluator": "judge.py:evaluate",
    "development": "dev.json",
    "test": "",
    "targets": ["solver.py#module"],
    "direction": "min",
    "guards": {},
}
BASELINE = {
    "valid": True,
    "score": 12,
    "direction": "min",
    "metrics": {"bks": 928.435173, "signedGapPct": 44.67325, "work": 1},
    "feedback": "",
    "artifacts": {},
}
STRATEGY = PRESETS["quick"] | {"target": 812.2793}


def test_design_preview_keeps_reference_metrics_and_stop_target_local():
    draft = Draft.prepare(
        {
            "files": FILES,
            "config": CONFIG | {"guards": {"bks": "min", "work": "max"}},
            "baseline": BASELINE,
            "strategy": STRATEGY,
        }
    )
    options = {
        "mode": "chat",
        "action": "reuse",
        "soft": "",
        "sample": False,
        "read": ["solver.py"],
    }
    payload = draft.context({"targets": CONFIG["targets"]}, options, {})
    assert payload["baseline"] == {"score": 12, "metrics": {"work": 1}}
    assert payload["guards"] == {"work": "max"}
    assert "812.2793" not in json.dumps(payload)
    for name in ("judge.py", "reference.py"):
        with pytest.raises(ValueError, match="取消勾选"):
            draft.context(
                {"targets": CONFIG["targets"]}, options | {"read": [name]}, {}
            )


def test_new_project_rejects_reference_metrics_as_search_guards(monkeypatch):
    scores = []
    monkeypatch.setattr(task, "score", lambda *_: scores.append(BASELINE) or BASELINE)
    for name in ("bks", "signedGapPct", "SIGNED_GAP_PCT"):
        with pytest.raises(ValueError, match="本地参考指标"):
            search.prepare(
                FILES,
                CONFIG | {"searchGuards": {name: "min"}},
                STRATEGY,
                2,
                contextual=True,
            )
    assert not scores
    plan = search.prepare(
        FILES, CONFIG | {"searchGuards": {"work": "min"}}, STRATEGY, 2, contextual=True
    )
    assert plan["baseline"]["metrics"] == BASELINE["metrics"]
    assert plan["proposalContext"]["searchGuards"] == {
        "work": {"direction": "min", "baseline": 1}
    }
    for marker in ("bks", "44.67325", "928.435173", "812.2793"):
        assert marker not in plan["promptPreview"]


def test_builtin_circle_judge_is_kept_local():
    files = scope.directory(Path("examples/quickstart/circle-packing"))
    assert frozen.designer_local(files)


def test_historical_prompt_reconstruction_keeps_its_original_guard(monkeypatch):
    monkeypatch.setattr(task, "score", lambda *_: BASELINE)
    plan = search.prepare(
        FILES,
        CONFIG | {"searchGuards": {"bks": "min"}},
        STRATEGY,
        2,
        replay_record={"proposalContext": {}, "promptPreview": "saved preview"},
    )
    assert plan["proposalContext"]["searchGuards"]["bks"]["baseline"] == 928.435173


def test_reference_code_is_blocked_as_an_editable_region():
    cfg = CONFIG | {"targets": ["reference.py#module"]}
    draft = Draft.prepare({"files": FILES, "config": cfg, "strategy": STRATEGY})
    with pytest.raises(ValueError, match="选区"):
        draft.context(
            cfg,
            {
                "mode": "chat",
                "action": "reuse",
                "soft": "",
                "sample": False,
                "read": [],
            },
            {},
        )
    with pytest.raises(ValueError, match="选区"):
        search.prepare(FILES, cfg, STRATEGY, 2, contextual=True)
    with pytest.raises(ValueError, match="业务说明"):
        search.prepare(
            FILES,
            CONFIG | {"description": "BKS = 928.435173"},
            STRATEGY,
            2,
            contextual=True,
        )
