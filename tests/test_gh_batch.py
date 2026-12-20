"""No live proposals or independent scenarios. Exercise the real OpenEvolve worker."""

import json
import sys
from copy import deepcopy
from threading import Barrier, Lock

import pytest

from algo_rsi.agent import CodexAgent
from algo_rsi.custom.strategy import PRESETS
from algo_rsi.projects import batch, history, scope, workspace
from algo_rsi.server import Workspace


def test_guard_is_per_case_not_net_and_is_applied_before_score():
    base = [
        {"valid": True, "name": n, "vehicles": 2, "distance": 100} for n in ("a", "b")
    ]
    same_total = [base[0] | {"vehicles": 1}, base[1] | {"vehicles": 3}]
    for i in (0, 1, 2, None):
        status, reason, failures = batch._decision(same_total, base, i)
        assert status == "guard" and "b" in reason
        assert failures[0]["value"] == 3
    worse = [r | {"distance": 106} for r in base]
    assert batch._decision(worse, base, 0)[0] == "passed"
    assert batch._decision(worse, base, 1)[0] == "performance"
    assert batch._decision(worse, base, 2)[0] == "passed"


def test_cumulative_batches_only_dispatch_unseen_cases(monkeypatch):
    calls = []
    lock = Lock()
    barrier = Barrier(3)

    def run(case, source):
        with lock:
            calls.append(case["name"])
        if int(case["name"]) >= 3:
            barrier.wait(timeout=3)
        return {"valid": True, "name": case["name"], "vehicles": 1, "distance": 1}

    monkeypatch.setattr(batch, "_run", run)
    data = [{"name": str(i)} for i in range(6)]
    previous = None
    for stage in range(3):
        previous = batch.measure(data, "source", stage=stage, previous=previous)
        assert previous["valid"] == (stage == 2)
        assert previous["score"] == (6 if stage == 2 else None)
    assert sorted(calls) == list("012345")


@pytest.mark.skipif(sys.platform != "darwin", reason="macOS solver sandbox")
def test_openevolve_three_stages_and_guard_exclusion(tmp_path, monkeypatch):
    cli = tmp_path / "fake"
    cli.write_text(
        f"#!{sys.executable} -S\n"
        + r"""import json,sys
payload=json.loads(sys.stdin.read().splitlines()[-1])
label=payload["id"]
if label=="P02":
    summary=payload["feedback"][-1]["screening"]
    assert summary["status"]=="guard" and summary["assessed"]==1
    assert "routes" not in summary
assert "NODE_COORD_SECTION" not in str(payload)
assert "judge.py" not in str(payload)
assert "test.json" not in str(payload)
source=payload["regions"]["greedy.py#module"]
if label=="P01":
    source=source.replace("key = (begin, distance","key = (distance, begin")
else:
    source+="\n"+label+" = 1\n"
response=json.dumps({"hypothesis":"test","changes":{"greedy.py#module":source}})
print(json.dumps(dict(type="thread.started",thread_id="local")))
print(json.dumps(dict(type="turn.started")))
print(json.dumps(dict(type="item.completed",item=dict(type="agent_message",text=response))))
print(json.dumps(dict(type="turn.completed",usage=dict(output_tokens=5))))
"""
    )
    cli.chmod(0o700)
    monkeypatch.setattr(
        workspace, "codex", lambda name: CodexAgent(model=name, executable=str(cli))
    )
    app = Workspace(tmp_path / "repo", tmp_path / "data", None)
    meta = app.write("/api/projects/inspect", {"id": "gh-greedy"})
    plan = app.write(
        "/api/projects/plan",
        {
            "config": meta["config"],
            "snapshot": meta["snapshot"],
            "strategy": PRESETS["standard"] | {"iterations": 3},
            "limit": 3,
            "trusted": True,
        },
    )
    assert plan["baseline"]["score"] == 77363.7
    key = app.write(
        "/api/projects/start",
        {"ticket": plan["ticket"], "confirm": plan["token"], "consent": True},
    )
    app.projects.worker.join(timeout=25)
    folder = app.projects.folder(key["id"])
    record = history.load(folder)
    assert record["status"] == "completed"
    assert record["selected"] == "P00" and record["testReport"] is None
    first, *rest = record["events"]
    result = first["evaluation"]
    assert result["artifacts"]["stages"][0]["status"] == "guard"
    assert len(result["artifacts"]["instances"]) == 1 and result["score"] is None
    assert len(rest) == 2 and all(r["verdict"] == "tie" for r in rest)
    for r in rest:
        assert r["parent"] != "P01" and "P01" not in r["elites"]
        assert [s["count"] for s in r["evaluation"]["artifacts"]["stages"]] == [1, 3, 6]
    monkeypatch.setattr(
        batch.gh_host, "solve", lambda *a: pytest.fail("replay reran solver")
    )
    assert app.write("/api/projects/verify", key) == {"verified": True}
    data = batch.cases(meta["files"], record["config"])
    for field in ("instances", "stages", "seconds"):
        altered = deepcopy(rest[-1]["evaluation"])
        if field == "seconds":
            altered["artifacts"]["stages"][0]["seconds"] = 0
        else:
            altered["artifacts"][field].pop()
        with pytest.raises(ValueError):
            batch.replay(data, altered, baseline=record["baseline"], cascade=True)
    changed = deepcopy(record)
    changed["events"][-1]["evaluation"]["artifacts"]["instances"][0]["routes"][0].pop()
    history.store(folder, changed)
    with pytest.raises(ValueError):
        workspace.search.verify(folder)


def test_confirmation_binds_data_and_both_guards():
    files = scope.directory(batch.ROOT)
    cfg = scope.inspect(files)["config"]
    assert batch.registered(files, cfg)
    for field in ("guards", "searchGuards"):
        with pytest.raises(ValueError, match="车次"):
            batch.registered(files, cfg | {field: {}})
    with pytest.raises(ValueError, match="登记"):
        batch.registered(files | {"dev.json": "[]"}, cfg)
    assert json.loads(files["dev.json"])[0]["name"] == "R1_4_1"


def test_holdout_rejects_one_extra_vehicle_despite_lower_total_distance(monkeypatch):
    # Synthetic observations, separate from the real embargoed data.
    data = [{"name": f"synthetic-{i}"} for i in range(12)]
    monkeypatch.setattr(batch, "cases", lambda files, cfg, test: data if test else None)

    def observation(case, source):
        candidate = source == "new"
        count = 3 if case == data[0] else 1
        return {
            "name": case["name"],
            "distance": 90 if candidate else 100,
            "valid": True,
            "vehicles": count if candidate else 2,
        }

    monkeypatch.setattr(batch, "_run", observation)
    report = batch.assess({"greedy.py": "old"}, {}, {"greedy.py": "new"})
    assert not report["passed"] and "synthetic-0" in report["reason"]
    assert (
        report["candidate"]["metrics"]["vehicles"]
        < report["baseline"]["metrics"]["vehicles"]
    )
    assert report["candidate"]["score"] is None
    assert report["candidate"]["artifacts"]["stages"][0]["status"] == "guard"


@pytest.mark.parametrize(
    "error,code",
    [(ValueError("求解器运行超时"), "timeout"), (OSError("private"), "execution")],
)
def test_execution_failure_is_distinct_and_replayable(monkeypatch, error, code):
    def fail(*args):
        raise error

    monkeypatch.setattr(batch.gh_host, "solve", fail)
    data = [{"name": "a", "raw": "unused"}]
    result = batch.measure(data, "pass")
    assert "private" not in str(result)
    assert batch.feedback(result)["status"] == "execution_error"
    assert batch.feedback(result)["errors"] == [code]
    assert batch.replay(data, result) == result


def test_unavailable_holdout_baseline_blocks_comparison(monkeypatch):
    data = [{"name": "a"}]
    monkeypatch.setattr(batch, "cases", lambda *a, **kw: data)

    def fail(case, source):
        assert source == "old"
        return {"valid": False, "feedback": "no solution", **case}

    monkeypatch.setattr(batch, "_run", fail)
    report = batch.assess({"greedy.py": "old"}, {}, {"greedy.py": "new"})
    assert not report["passed"]
    assert "未评测" in report["candidate"]["feedback"]
    assert report["candidate"]["artifacts"] == {}
