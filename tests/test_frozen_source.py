"""Historical views never become model grants or client-owned snapshots."""

import io
import json
import shutil
import subprocess
import sys
import zipfile
from hashlib import sha256
from pathlib import Path

import pytest

from algo_rsi.projects import frozen, history
from algo_rsi.server import Problem, Workspace

PROJECT = "32a8ed3cee64408787c85da44c5f2b09"


@pytest.fixture
def app(tmp_path):
    return Workspace(tmp_path / "repo", tmp_path / "data", None)


def reuse(app):
    return app.write("/api/projects/inspect", {"reuse": PROJECT})


def request(meta, **updates):
    return {
        "snapshot": meta["snapshot"],
        "config": meta["config"] | updates,
        "trusted": True,
        "limit": 2,
        "strategy": meta["reuse"]["strategy"],
    }


def test_source_is_verified_p00_not_the_winner_and_data_stays_local(app):
    source = app.read("/api/projects/frozen-source", {"id": [PROJECT]})
    folder = history.BUNDLED / PROJECT
    record = history.load(folder)
    files = history.snapshot(folder, record)
    assert source["files"] == history.select(folder, record, "P00")["sources"]
    assert source["files"] != history.select(folder, record, record["best"])["sources"]
    assert source["spans"] == {
        "solver.py#block:first_stop": [8, 9],
        "solver.py#block:next_stop": [11, 12],
    }
    meta = reuse(app)
    assert meta["reused"] and meta["files"] == source["files"]
    assert meta["snapshot"] != record["snapshot"]
    assert meta["reuse"]["strategy"] == record["strategy"]
    assert not (
        {
            "modelPolicy",
            "token",
            "ticket",
            "events",
            "trusted",
            "selftestGate",
            "approvedDependencies",
        }
        & meta.keys()
    )
    for name in ("dev.json", "test.json", "judge.py", "rsi.json"):
        for view in (meta, source):
            assert json.dumps(files[name]) not in json.dumps(view)
    with pytest.raises((Problem, ValueError)):
        app.read("/api/projects/frozen-source", {"id": [PROJECT], "pick": ["P08"]})
    with pytest.raises(Problem):
        app.write("/api/projects/inspect", {"reuse": PROJECT, "files": {}})


def test_missing_or_swapped_snapshot_is_not_reconstructed(app):
    local = app.projects.root / PROJECT
    shutil.copytree(history.BUNDLED / PROJECT, local)
    (local / "snapshot.json").unlink()
    with pytest.raises(Problem, match="快照"):
        reuse(app)
    with pytest.raises(Problem, match="快照"):
        app.read("/api/projects/frozen-source", {"id": [PROJECT]})
    (local / "snapshot.json").write_text("{}")
    with pytest.raises(Problem, match="校验失败"):
        reuse(app)


@pytest.mark.parametrize(
    "override",
    [
        {"entry": "judge.py:evaluate"},
        {"development": "test.json", "test": "dev.json"},
        {"targets": ["solver.py#module"]},
        {"targets": ["judge.py#module"]},
        {"targets": ["travel.py#module"]},
    ],
)
def test_reuse_cannot_choose_hidden_inputs_or_expand_scope(app, override):
    meta = reuse(app)
    with pytest.raises(Problem, match="复用草稿"):
        app.write("/api/projects/plan", request(meta, **override))


@pytest.mark.skipif(sys.platform != "darwin", reason="sandbox-exec required")
def test_new_draft_resets_pending_consent_and_passed_test_without_touching_history(app):
    meta = reuse(app)
    folder = history.BUNDLED / PROJECT
    record = history.load(folder)
    assert meta["reuse"]["checks"]
    test = app.write(
        "/api/projects/selftest",
        {
            "snapshot": meta["snapshot"],
            "trusted": True,
            "config": meta["config"],
            "examples": [],
        },
    )
    assert test["status"] == "passed"
    assert all("outputs" not in item for item in test["rows"])
    plan = app.write("/api/projects/plan", request(meta))
    assert (
        plan["baseline"]["score"] == 158 and plan["selftestGate"]["status"] == "passed"
    )
    second = reuse(app)
    assert second["snapshot"] != meta["snapshot"]
    with pytest.raises(Problem, match="计划失效"):
        app.write(
            "/api/projects/start",
            {"ticket": plan["ticket"], "confirm": plan["token"], "consent": True},
        )
    with pytest.raises(Problem, match="重新导入"):
        app.write("/api/projects/plan", request(meta))
    with pytest.raises(Problem, match="优化目标已变化"):
        app.write("/api/projects/plan", request(second, goal="最小化 GAP"))
    new = app.write("/api/projects/plan", request(second, description="重新描述问题"))
    assert app.projects.pending[2]["config"]["description"] == "重新描述问题"
    assert new["selftestGate"]["status"] == "stale"
    assert new["ticket"] and new["token"] != plan["token"]
    assert history.load(folder) == record and app.projects.worker is None


@pytest.mark.skipif(sys.platform != "darwin", reason="sandbox-exec required")
def test_local_only_score_has_no_start_ticket_even_after_editing_description(
    app, monkeypatch
):
    files = history.raw(history.BUNDLED / PROJECT, "snapshot.json")
    monkeypatch.setattr(
        frozen, "_LOCAL_ONLY", {sha256(files["judge.py"].encode()).hexdigest()}
    )
    meta = reuse(app)
    assert meta["reuse"]["legacy"]
    with pytest.raises(Problem, match="优化目标已变化"):
        app.write("/api/projects/plan", request(meta, goal="最小化主分"))
    plan = app.write("/api/projects/plan", request(meta, description="修改问题"))
    assert plan["baseline"]["score"] == 158
    assert plan["ticket"] is None and plan["selftestGate"]["status"] == "restricted"
    with pytest.raises(Problem, match="计划失效"):
        app.write(
            "/api/projects/start",
            {"ticket": None, "confirm": plan["token"], "consent": True},
        )
    assert app.projects.worker is None


@pytest.mark.skipif(sys.platform != "darwin", reason="sandbox-exec required")
@pytest.mark.parametrize("pick", ["P00", "P08"])
def test_reimported_archive_does_not_restore_legacy_start_or_assistant(
    app, monkeypatch, pick
):
    folder = history.BUNDLED / PROJECT
    record = history.load(folder)
    with zipfile.ZipFile(io.BytesIO(history.download(folder, record, pick))) as z:
        files = {key: z.read(key).decode() for key in z.namelist()}
    monkeypatch.setattr(
        frozen, "_LOCAL_ONLY", {sha256(files["judge.py"].encode()).hexdigest()}
    )
    meta = app.write("/api/projects/inspect", {"files": files})
    assert meta["localOnly"] and meta["designerLocal"]
    assert not meta.get("reused")
    with pytest.raises(Problem, match="优化目标已变化"):
        app.write(
            "/api/projects/plan", request(meta | {"reuse": record}, goal="重新定义目标")
        )
    plan = app.write("/api/projects/plan", request(meta | {"reuse": record}))
    assert plan["ticket"] is None and plan["selftestGate"]["status"] == "restricted"
    assert app.projects.pending is None and app.projects.worker is None
    with pytest.raises(Problem, match="仅支持本地理解"):
        app.write("/api/assistant/prepare", {"files": files, "config": meta["config"]})
    assert app.assistant.session is None


def test_blind_judge_blocks_designer_but_allows_search(app):
    root = Path(__file__).resolve().parents[1] / "examples/projects/circle"
    files = {f.name: f.read_text() for f in root.iterdir() if f.is_file()}
    meta = app.write("/api/projects/inspect", {"files": files})
    assert meta["designerLocal"] and "localOnly" not in meta
    assert not frozen.block_reason(files, meta["config"])
    with pytest.raises(Problem, match="仅支持本地理解"):
        app.write(
            "/api/assistant/prepare",
            {
                "unified": True,
                "files": files,
                "config": meta["config"],
                "baseline": {"score": 1.5, "metrics": {"bks": 2.63}},
            },
        )
    assert app.assistant.session is None


def test_source_tree_escapes_source_and_marks_only_authorized_lines():
    subprocess.run(
        ["node", "--input-type=module"],
        input="""
import assert from 'node:assert/strict'
import {sourceTree,displaySource} from './web/frozen-source.js'
const data={files:{'x.py':'# before\\n<script>\\n# after','helper.py':'pass'},
targets:['x.py#block:x'],spans:{'x.py#block:x':[1,2]},protectedCount:3}
const html=sourceTree(data,'x.py')
assert.equal(html.includes('<script>'),false)
assert.equal((html.match(/is-editable/g)??[]).length,1)
assert.match(html,/is-editable[^&]*&lt;script&gt;/)
assert.doesNotMatch(displaySource(data,'helper.py'),/is-editable/)
""",
        cwd=Path(__file__).resolve().parents[1],
        text=True,
        check=True,
    )
