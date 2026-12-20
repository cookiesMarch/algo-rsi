"""Check the two creation paths with no provider or second scoring pass."""

import subprocess
from pathlib import Path

import pytest

from algo_rsi.custom import runtime, workspace
from algo_rsi.custom.strategy import PRESETS
from algo_rsi.projects import history, search, task
from algo_rsi.server import Problem, Workspace


@pytest.fixture
def app(tmp_path):
    return Workspace(tmp_path / "repo", tmp_path / "data", None)


def test_uploaded_preflight_shares_one_run_and_locates_bad_source(app, monkeypatch):
    sample = workspace.samples()["sample"]
    calls = []
    evaluate = runtime.evaluate

    def counted(*args):
        calls.append(1)
        return evaluate(*args)

    monkeypatch.setattr(runtime, "evaluate", counted)
    response = app.write("/api/custom/plan", sample)
    assert calls == [1]
    assert response["preflight"]["durationMs"] > 0
    assert response["preflight"] == app.uploads.pending[1]["preflight"]
    assert response["baseline"]["score"] == 128
    with pytest.raises(Problem, match=r"评测函数.*第 2 行"):
        app.write(
            "/api/custom/plan",
            sample | {"evaluator": "def evaluate(case, result):\n    1 +"},
        )
    assert app.uploads.pending is None


def test_project_preflight_untrusted_artifacts_cannot_attest(app, monkeypatch):
    files = {
        "solver.py": "def solve(x): return x",
        "judge.py": "def evaluate(run, data): return {}",
        "dev.json": "[1]",
    }
    meta = app.write("/api/projects/inspect", {"files": files})
    cfg = meta["config"] | {
        "goal": "min",
        "targets": ["solver.py#module"],
        "description": "test",
    }
    request = {
        "snapshot": meta["snapshot"],
        "trusted": True,
        "config": cfg,
        "limit": 1,
        "strategy": PRESETS["quick"],
    }
    calls = []

    def judge(*args):
        calls.append(1)
        return {
            "valid": True,
            "score": 5,
            "direction": "min",
            "metrics": {},
            "artifacts": {
                "benchmark": {"instance": "trusted"},
                "feasibility": {"checked": True, "passed": True},
            },
        }

    monkeypatch.setattr(task, "score", judge)
    response = app.write("/api/projects/plan", request)
    assert calls == [1]
    assert not response["trustedBenchmark"]
    assert response["preflight"]["durationMs"] >= 0
    folder = app.projects.root / ("f" * 32)

    record = search.begin(folder, files, app.projects.pending[2])
    history.store(folder, record | {"trustedBenchmark": True})
    result = app.read("/api/projects/run", {"id": [folder.name]})
    assert result["preflight"] == response["preflight"]
    assert not result["trustedBenchmark"]
    assert calls == [1]


@pytest.mark.parametrize(
    "failure, message",
    [
        (
            ValueError("求解器运行失败，请检查代码、输入与资源限制"),
            r"依赖.*solver.py.*第 1 行.*nonexistentlib",
        ),
        (ImportError("private /path/not-to-leak", name="pyvrp"), r"依赖.*pyvrp"),
    ],
)
def test_project_dependency_failure_shows_entry_and_line(
    app, monkeypatch, failure, message
):
    files = {
        "solver.py": "import nonexistentlib\ndef solve(x): return x",
        "judge.py": "def evaluate(run, data): return {}",
        "dev.json": "[1]",
    }
    meta = app.write("/api/projects/inspect", {"files": files})

    def fail(*args):
        raise failure

    monkeypatch.setattr(task, "score", fail)
    with pytest.raises(Problem, match=message) as error:
        app.write(
            "/api/projects/plan",
            {
                "snapshot": meta["snapshot"],
                "trusted": True,
                "config": meta["config"]
                | {
                    "goal": "min",
                    "targets": ["solver.py#module"],
                    "description": "test",
                },
                "limit": 1,
                "strategy": PRESETS["quick"],
            },
        )
    assert "private" not in str(error.value)
    assert app.projects.pending is None


def test_reports_separate_execution_from_feasibility():
    subprocess.run(
        ["node", "--input-type=module"],
        text=True,
        check=True,
        timeout=10,
        cwd=Path(__file__).resolve().parents[1],
        input=r"""
        import assert from 'node:assert/strict'
        import {confirmation,outcome,versions,planPage} from './web/project-views.js'
        import {report} from './web/custom-results.js'
        const baseline={valid:true,score:10367,metrics:{v:12},artifacts:{
          benchmark:{instance:'R1_4_1',dependency:'pyvrp==0.14.0',seed:42,seconds:5,target:10366.7,elapsed:4.9},
          feasibility:{checked:true,passed:true,checks:['客户覆盖','<bad>']}}}
        const rec={id:'r',baseline,preflight:{durationMs:5100,python:'3.12'},trustedBenchmark:true,
          strategy:{seed:12,iterations:1,islands:1,archive:1},limit:2,events:[],selected:'P00',best:'P00',
          config:{entry:'a.py:solve',evaluator:'judge.py:evaluate',development:'dev.json',direction:'min'},
          preview:{}}
        const rows=versions(rec)
        // The measured evidence stays on the preflight page. The consent
        // dialog only repeats the request limit, scope and disclosure.
        const review=confirmation(rec)
        assert.match(review,/发送给 Codex/)
        assert.match(review,/2 次/)
        assert.doesNotMatch(review,/基线报告|<bad>|undefined/)
        for(const html of [planPage(rec)]){
          for(const text of ['预检','基线报告','pyvrp==0.14.0','R1_4_1','5 秒','42','客户覆盖','可行解','10366.7','4.9 秒'])
            assert.ok(html.includes(text),text)
          assert.doesNotMatch(html,/<bad>|undefined/)
        }
        assert.match(outcome(rec,rows,rows[0],{}),/未达标.*0.3/)
        const reached={...rec,baseline:{...baseline,score:10366.7}}
        assert.match(outcome(reached,versions(reached),versions(reached)[0],{}),/已达标/)
        const forged=confirmation({...rec,trustedBenchmark:false})
        assert.match(forged,/未验证/)
        assert.doesNotMatch(forged,/已验证|可行解/)
        const single=report({...rec,trustedBenchmark:false,config:null,count:1,
          inputs:{direction:'min',limit:1,format:'csv',algorithm:'s'}},'P00')
        assert.match(single,/未验证/)
        assert.match(single,/评测器/)
        assert.match(single,/基线报告/)
        """,
    )
