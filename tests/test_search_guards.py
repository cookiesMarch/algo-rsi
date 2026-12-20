import asyncio
import io
import json
import sys
import zipfile
from hashlib import sha256

import pytest

from algo_rsi import definition
from algo_rsi.agent import routing
from algo_rsi.custom.strategy import PRESETS
from algo_rsi.experiment.records import now
from algo_rsi.projects import history, scope, search, task

FILES = {
    "solver.py": "def solve(payload):\n    return 0\n",
    "judge.py": """def evaluate(run, data):
    score = run(data)
    costs = {0: 4, 1: 3, 2: 4, 3: 5, 4: 5}
    metrics = {"cost": costs[score], "count": 1}
    return {"valid": True, "score": score, "direction": "max", "metrics": metrics,
            "feedback": ""}
""",
    "dev.json": '{"x":1}',
    "test.json": '{"x":2}',
}
CONFIG = scope.inspect(FILES)["config"] | {
    "description": "demo",
    "goal": "maximize",
    "direction": "max",
    "targets": ["solver.py#function:solve"],
    "searchGuards": {"cost": "min"},
    "guards": {"count": "max", "cost": "min"},
}


class ControlledProvider:
    def request(self, prompt, decode):
        data = json.loads(prompt.splitlines()[-1])
        attempt = int(data["id"][1:])
        if attempt == 4:
            feedback = data["feedback"][-1]
            assert feedback["searchGuard"]["observedScore"] == 3
            assert feedback["searchGuard"]["failures"][0]["name"] == "cost"
        text = json.dumps(
            {
                "hypothesis": "controlled test",
                "changes": {
                    "solver.py#function:solve": f"def solve(payload):\n    return {attempt}\n"
                },
            }
        )
        return {
            "prompt": prompt,
            "prompt_sha256": sha256(prompt.encode()).hexdigest(),
            "response": decode(text),
            "response_text": text,
            "requested_model": routing.LEGACY_MODEL,
            "model": None,
            "usage": None,
            "elapsed_ms": 0,
            "status": "ok",
        }


@pytest.mark.skipif(sys.platform != "darwin", reason="macOS project runner required")
def test_guarded_openevolve_and_replay(tmp_path):
    strategy = PRESETS["quick"] | {"iterations": 4}
    plan = search.prepare(FILES, CONFIG, strategy, 4, contextual=True)
    folder = tmp_path / "search-guards"
    record = search.begin(folder, FILES, plan)

    def admit(start):
        start["at"] = now()
        return True

    trial = search.Trial(folder, FILES, record, ControlledProvider())
    asyncio.run(trial.run(admit, lambda: None))
    p1, p2, p3, p4 = record["events"]
    assert p1["verdict"] == p2["verdict"] == "promoted"
    assert p3["verdict"] == "invalid_candidate"
    assert p3["evaluation"]["searchGuard"]["observedScore"] == 3
    assert "cost 4 → 5" in p3["reason"]
    assert "P03" not in trial.search.programs
    assert "P03" not in trial.search.archive
    assert p4["parent"] != "P03"
    assert trial.feedback[2]["searchGuard"] == p3["evaluation"]["searchGuard"]
    assert record["best"] == "P02"  # Cost 4 equals P00, even after P01 reached 3.
    assert record["testReport"]["passed"]
    assert search.verify(folder) == {"verified": True}
    with zipfile.ZipFile(io.BytesIO(history.download(folder, record, "P02"))) as bundle:
        assert json.loads(bundle.read("rsi.json")) == CONFIG


def test_missing_metric_and_increasing_guard():
    result = {"valid": True, "score": 9, "metrics": {"served": 3}, "feedback": ""}
    config = {"searchGuards": {"served": "max", "unused": "min"}}
    baseline = {"served": 4, "unused": 1}
    rejected = task.enforce_search_guards(result, config, baseline)
    assert not rejected["valid"] and rejected["score"] is None
    assert rejected["searchGuard"]["failures"] == [
        {"name": "served", "direction": "max", "baseline": 4, "value": 3},
        {"name": "unused", "direction": "min", "baseline": 1, "value": None},
    ]
    assert (
        task.enforce_search_guards(result, {"guards": {"served": "max"}}, baseline)
        == result
    )
    with pytest.raises(ValueError, match="开发基线缺少搜索保护指标"):
        task.enforce_search_guards(result, config, {})


def test_assistant_preserves_both_stages_and_reuses_judge():
    draft = definition.Draft.prepare({"files": FILES, "config": CONFIG})
    assert draft.info["searchGuards"] == {"cost": "min"}
    assert draft.info["guards"] == {"count": "max", "cost": "min"}
    applied = draft.local(
        {
            "definition": CONFIG | {"constraints": ""},
            "action": "reuse",
            "soft": "",
            "checker": "",
            "evaluator": "",
            "confirmed": True,
        }
    )
    assert applied["config"] == CONFIG
    assert applied["files"]["judge.py"] == FILES["judge.py"]
    assert applied["experiment"]["acceptance"]["searchGuards"] == {"cost": "min"}


@pytest.mark.skipif(sys.platform != "darwin", reason="macOS project runner required")
def test_independent_only_metric_may_be_absent_during_search():
    files = FILES | {
        "judge.py": FILES["judge.py"].replace(
            'return {"valid": True',
            'if data["x"] == 1:\n        del metrics["count"]\n    return {"valid": True',
        )
    }
    assert task.score(files, CONFIG)["valid"]
    assert task.score(files, CONFIG, test=True)["metrics"]["count"] == 1
    legacy = CONFIG.copy()
    del legacy["searchGuards"]
    plan = search.prepare(files, legacy, PRESETS["quick"], 2, contextual=True)
    assert plan["config"]["searchGuards"] == {}
    assert plan["config"]["guards"] == legacy["guards"]
    with pytest.raises(ValueError, match="评测结果缺少指定的保护指标"):
        task.score(files, legacy)
