"""Local display names are applied only to the project history views."""

import json
import subprocess
from pathlib import Path

import pytest

from algo_rsi.experiment.records import digest
from algo_rsi.projects import history
from algo_rsi.projects.workspace import _run_labels
from algo_rsi.server import Workspace

LOCAL = "a" * 32
UNNAMED = "b" * 32
BUNDLED = "c" * 32


def _record(root, key):
    folder = root / key
    folder.mkdir(parents=True)
    files = {"solver.py": "def solve(x): return x\n"}
    (folder / "snapshot.json").write_text(json.dumps(files))
    record = {
        "id": key,
        "config": {
            "title": "原项目",
            "description": "一个实验",
            "goal": "最小化",
            "direction": "min",
            "evaluator": "judge.py:evaluate",
            "test": "",
            "guards": {},
        },
        "createdAt": "2026-12-20T00:00:00Z",
        "status": "completed",
        "mode": "offline",
        "best": "P00",
        "reason": "",
        "snapshot": digest(files),
        "baseline": {"valid": True, "score": 5},
        "events": [],
    }
    history.store(folder, record)
    return record


def test_local_labels_only_change_display(tmp_path, monkeypatch):
    data = tmp_path / "data"
    frozen = _record(data / "projects", LOCAL)
    _record(data / "projects", UNNAMED)
    bundled = tmp_path / "bundled"
    _record(bundled, BUNDLED)
    monkeypatch.setattr(history, "BUNDLED", bundled)
    labels = data / "run-labels.json"
    labels.write_text(json.dumps({LOCAL: " D <试验> ", BUNDLED: "应忽略"}))
    app = Workspace(tmp_path / "repo", data, None)
    labels.unlink()  # Startup reads the mapping once.

    state = app.read("/api/projects/state", {})
    assert {row["id"]: row["title"] for row in state["records"]} == {
        LOCAL: "D <试验>",
        UNNAMED: "原项目",
        BUNDLED: "原项目",
    }
    current = app.read("/api/projects/run", {"id": [LOCAL]})
    assert current["displayTitle"] == "D <试验>"
    assert current["config"] == frozen["config"]
    assert current["experiment"]["title"] == frozen["config"]["title"]
    assert history.load(data / "projects" / LOCAL) == frozen
    for key in (UNNAMED, BUNDLED):
        assert "displayTitle" not in app.read("/api/projects/run", {"id": [key]})
    subprocess.run(
        ["node", "--input-type=module", "-", json.dumps(current)],
        input=r"""
        import assert from 'node:assert/strict'
        import {delivery} from './web/custom-results.js'
        import {studySummary} from './web/gh-results.js'
        const record = JSON.parse(process.argv[2])
        const render = r => delivery(r, [{id:'P00',evaluation:r.baseline}], 'P00', '')
        assert.match(render(record), /<h1>D &lt;试验&gt;<\/h1>/)
        const study={kind:'pyvrp',objective:'totalDistance',seconds:5,workers:6,seed:42}
        assert.match(studySummary({...record,study}), /<b>GH1000 · 初始算法 PyVRP<\/b>/)
        delete record.displayTitle
        assert.match(render(record), /<h1>原项目<\/h1>/)
        assert.match(studySummary({...record,study}), /<b>GH1000 · 实验 B · 初始算法 PyVRP<\/b>/)
        """,
        text=True,
        cwd=Path(__file__).resolve().parents[1],
        check=True,
        timeout=10,
    )


@pytest.mark.parametrize("data", [b"{", b"\xff", b"[]", b" " * (64 * 1024 + 1)])
def test_invalid_label_file_is_ignored(tmp_path, data):
    labels = tmp_path / "run-labels.json"
    labels.write_bytes(data)
    assert _run_labels(labels) == {}


def test_invalid_entries_and_symlink_are_ignored(tmp_path):
    labels = tmp_path / "run-labels.json"
    assert _run_labels(labels) == {}
    target = tmp_path / "labels.json"
    target.write_text(
        json.dumps(
            {
                LOCAL: "有效",
                "bad-id": "无效",
                UNNAMED: "\n多行",
                BUNDLED: " ",
                "d" * 32: "x" * 121,
                "e" * 32: 42,
            }
        )
    )
    assert _run_labels(target) == {LOCAL: "有效"}
    labels.symlink_to(target)
    assert _run_labels(labels) == {}


def test_archived_names_travel_with_history_without_changing_local_runs(
    tmp_path, monkeypatch
):
    data = tmp_path / "data"
    bundled = tmp_path / "bundled"
    monkeypatch.setattr(history, "BUNDLED", bundled)
    frozen = _record(bundled, BUNDLED)
    _record(data / "projects", LOCAL)
    title = "原项目 · Codex"
    (bundled / "run-labels.json").write_text(
        json.dumps({BUNDLED: title, LOCAL: "仅限归档"})
    )
    app = Workspace(tmp_path / "repo", data, None)
    rows = app.read("/api/projects/state", {})["records"]
    assert {r["id"]: r["title"] for r in rows} == {LOCAL: "原项目", BUNDLED: title}
    query = {"id": [BUNDLED]}
    assert app.read("/api/projects/run", query)["displayTitle"] == title
    app.manage_catalog(
        {"key": "project:" + BUNDLED, "action": "rename", "title": "自取名"}
    )
    assert app.read("/api/projects/run", query)["displayTitle"] == "自取名"
    assert history.load(bundled / BUNDLED) == frozen
