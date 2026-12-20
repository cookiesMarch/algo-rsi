"""Single-set results, optional holdouts, and effective limits across adapters."""

import io
import json
import subprocess
import sys
import zipfile
from pathlib import Path

import pytest

from algo_rsi.custom import workspace
from algo_rsi.projects import history, scope, task
from algo_rsi.server import Problem, Workspace


def test_split_is_optional_and_checks_the_actual_data(tmp_path):
    app = Workspace(tmp_path / "repo", tmp_path / "data", None)
    sample = workspace.samples()["sample"]
    for name in ("testFormat", "testText"):
        sample.pop(name)
    options = {"upload": True, "format": "csv", "text": sample["text"], "count": 1}
    split = app.write("/api/datasets/split", options)
    plan = app.write(
        "/api/custom/plan",
        sample
        | {
            "text": split["development"],
            "testText": split["test"],
            "testFormat": "csv",
        },
    )
    assert (plan["count"], plan["testCount"], plan["baseline"]["score"]) == (3, 1, 118)
    single = json.loads(workspace.samples()["sampleJson"])[0]
    text = json.dumps(single)
    with pytest.raises(Problem, match="单数据集"):
        app.write("/api/datasets/split", options | {"format": "json", "text": text})
    result = app.write("/api/custom/plan", sample | {"format": "json", "text": text})
    assert (result["count"], result["testCount"], result["baseline"]["score"]) == (
        1,
        0,
        44,
    )
    with pytest.raises(Problem, match="重合"):
        app.write(
            "/api/custom/plan",
            sample
            | {
                "format": "json",
                "text": text,
                "testText": json.dumps([single]),
                "testFormat": "json",
            },
        )


def test_no_manifest_download_remembers_split_and_time_limit(tmp_path, monkeypatch):
    files = {
        "solver.py": "def solve(case): return case",
        "judge.py": "def evaluate(run,data): return {}",
        "orders.json": "[1,2]",
    }
    config = scope.inspect(files)["config"] | {
        "description": "orders",
        "goal": "minimize",
        "targets": ["solver.py#module"],
        "solverSeconds": 2,
        "test": "rsi_holdout_1.json",
    }
    files[config["test"]] = "[3]"
    scope.validate(files, config)
    before = files.copy()
    monkeypatch.setattr(
        history,
        "select",
        lambda *_: {"sources": {"solver.py": files["solver.py"]}, "sha": "ok"},
    )
    monkeypatch.setattr(history, "snapshot", lambda *_: files.copy())
    archive = history.download(tmp_path, {"config": config}, "P00")
    with zipfile.ZipFile(io.BytesIO(archive)) as z:
        restored = {k: z.read(k).decode() for k in z.namelist()}
    assert scope.inspect(restored)["config"] == config and files == before
    for seconds in (0, 4, True, 1.5, None):
        with pytest.raises(ValueError, match="求解时限"):
            scope.validate(files, config | {"solverSeconds": seconds})


@pytest.mark.skipif(sys.platform != "darwin", reason="macOS project runner required")
def test_time_limit_is_applied_to_each_solve():
    files = {
        "solver.py": "import time\ndef solve(case):\n    time.sleep(1.2)\n    return case",
        "judge.py": """def evaluate(run, data):
    return dict(valid=True,score=run(data[0]),direction="min",metrics={},feedback="")
""",
        "orders.json": "[2]",
    }
    cfg = scope.inspect(files)["config"] | {"solverSeconds": 1}
    with pytest.raises(ValueError, match="超时"):
        task.score(files, cfg)
    assert task.score(files, cfg | {"solverSeconds": 2})["score"] == 2


def test_custom_target_and_fixed_comparator_are_distinct():
    subprocess.run(
        ["node", "--input-type=module"],
        check=True,
        timeout=10,
        text=True,
        cwd=Path(__file__).resolve().parents[1],
        input="""
        import assert from 'node:assert/strict'
        import {targetResult} from './web/preflight.js'
        const baseline={valid:true,score:10437.2,artifacts:{benchmark:{target:10366.7,seconds:5},
            feasibility:{checked:true,passed:true}}}
        const html=targetResult({baseline,config:{direction:'min'},trustedBenchmark:true,strategy:{target:10500}},
            {id:'P00',evaluation:baseline})
        assert.match(html,/已达标.*开发目标分 ≤ 10500/)
        assert.match(html,/未达标.*固定对照 ≤ 10366.7/)
    """,
    )
