"""Public examples have no private snapshots, agent receipts or write paths."""

import io
import math
import re
import shutil
from zipfile import ZipFile

import pytest

from algo_rsi.experiment.records import digest
from algo_rsi.projects import history
from algo_rsi.server import Problem, Workspace

CIRCLE = "874af9a4775b4f4589d805552bf53d9b"
DELIVERY = "69669424caa248d19a80af7c6ba2b256"


@pytest.fixture
def app(tmp_path):
    return Workspace(tmp_path / "repo", tmp_path / "data", None)


def test_featured_order_and_local_precedence(app):
    rows = app.read("/api/projects/state", {})["records"]
    assert [r["id"] for r in rows[:2]] == [CIRCLE, DELIVERY]
    assert all(r["bundled"] and r["showcase"] for r in rows[:2])
    # A local journal always wins, even if its contents differ from the example.
    local = app.projects.root / CIRCLE
    local.mkdir(parents=True)
    history.store(
        local,
        {
            "id": CIRCLE,
            "status": "completed",
            "mode": "offline",
            "reason": "",
            "createdAt": "",
            "config": {"title": "本地原件"},
            "best": "P00",
            "events": [],
        },
    )
    rows = app.read("/api/projects/state", {})["records"]
    assert [r["title"] for r in rows if r["id"] == CIRCLE] == ["本地原件"]
    assert rows[0]["featuredRank"] == 1 and not rows[0]["bundled"]
    assert app.projects.folder(CIRCLE) == local


@pytest.mark.parametrize("key", [CIRCLE, DELIVERY])
def test_public_versions_are_read_only_and_only_contain_algorithm_code(app, key):
    record = app.read("/api/projects/run", {"id": [key]})
    assert record["showcase"] and record["showcaseVersion"] == 1
    assert not record.get("technicalOverview", {}).get("canGenerate")
    for path, body in [
        ("verify", {"id": key}),
        ("verify", {"id": key, "scope": "savedOutputs"}),
        ("overview-preview", {"id": key}),
        ("overview", {"id": key}),
    ]:
        with pytest.raises(Problem) as caught:
            app.write("/api/projects/" + path, body)
        assert caught.value.status in (404, 409)
    for path in ("frozen-source", "stability"):
        with pytest.raises(Problem):
            app.read("/api/projects/" + path, {"id": [key]})

    allowed = (
        {"solver.py"}
        if key == CIRCLE
        else {"algorithm.py", "operators.py", "policy.py"}
    )
    query = {"id": [key], "pick": [record["best"]]}
    winner = app.read("/api/projects/version", query)
    with ZipFile(io.BytesIO(app.read("/api/projects/download", query))) as z:
        assert len(z.namelist()) == len(allowed)
        assert {name: z.read(name).decode() for name in z.namelist()} == winner[
            "sources"
        ]
    folder = history.BUNDLED.parent / "showcase-v1" / key
    assert {p.name for p in folder.iterdir()} == {
        "record.json",
        "P00.json",
        *(row["id"] + ".json" for row in record["events"]),
    }
    sources = {}
    for row in [{"id": "P00"}, *record["events"]]:
        version = history.select(folder, record, row["id"])
        assert version.keys() == {"sha", "sources", "diff"}
        files = version["sources"]
        if files:
            assert files.keys() == allowed and digest(files) == version["sha"]
            sources[row["id"]] = files
            if "parent" in row:
                assert version["diff"] == history.difference(
                    sources[row["parent"]], files
                )
        else:
            assert row["hasVersion"] is False and not version["diff"]
    unsafe = re.compile(
        r'(?i)(?:/(?:Users|home|var|tmp|private|opt|Volumes)/|https?://|prompt|receipt|token|credential|secret|password|\.git\b|"(?:snapshot|evidence|judge\.py|testHash|data|coordinates|customers)"\s*:)'
    )
    for path in folder.iterdir():
        assert not unsafe.search(path.read_text()), path.name
    assert not (app.projects.root / key).exists()


def test_nonrounded_solution_and_business_checks(app):
    circle = app.read("/api/projects/run", {"id": [CIRCLE]})
    assert circle["best"] == "P06" and circle["selected"] == "P00"
    best = next(e["evaluation"] for e in circle["events"] if e["id"] == "P06")
    circles = best["artifacts"]["circles"]
    assert len(circles) == 26
    for i, (x, y, r) in enumerate(circles):
        assert r > 0 and r <= x <= 1 - r and r <= y <= 1 - r
        assert all(
            (x - a) ** 2 + (y - b) ** 2 >= (r + s) ** 2 for a, b, s in circles[:i]
        )
    assert math.fsum(r for _, _, r in circles) == best["score"]
    assert best["score"] == circle["solutionReview"]["saved"] == 2.6359830849170796
    assert best["score"] < best["metrics"]["bks"]
    delivery = app.read("/api/projects/run", {"id": [DELIVERY]})
    assert delivery["best"] == delivery["selected"] == delivery["frozen"] == "P40"
    assert delivery["testReport"]["passed"]
    citations = [
        v
        for stage in delivery["technicalOverview"]["report"]["stages"]
        for v in stage["versions"]
    ]
    parents = {e["id"]: e["parent"] for e in delivery["events"]}
    node = delivery["best"]
    for cited in reversed(citations):
        assert node == cited
        node = parents[node]
    assert node == "P00"
    for base, better, expected in [
        (
            delivery["baseline"],
            delivery["events"][-1]["evaluation"],
            (271303.0, 241291.6),
        ),
        (
            delivery["testReport"]["baseline"],
            delivery["testReport"]["candidate"],
            (257112.8, 227623.4),
        ),
    ]:
        assert (base["score"], better["score"]) == expected
        before = base["artifacts"]["instances"]
        after = better["artifacts"]["instances"]
        assert len(before) == len(after) == 6
        for a, b in zip(before, after, strict=True):
            assert (
                a["name"] == b["name"] and b["valid"] and b["vehicles"] <= a["vehicles"]
            )
            assert b["distance"] < a["distance"]
            assert sorted(n for route in b["routes"] for n in route) == list(
                range(1, 1001)
            )
        assert math.isclose(math.fsum(i["distance"] for i in after), better["score"])


def test_replaced_public_assets_do_not_become_downloads(app, tmp_path, monkeypatch):
    public = history.BUNDLED.parent / "showcase-v1" / CIRCLE
    folder = tmp_path / "showcase-v1" / CIRCLE
    shutil.copytree(public, folder)
    monkeypatch.setattr(history, "BUNDLED", tmp_path / "projects")
    assert app.read("/api/projects/run", {"id": [CIRCLE]})["showcase"]
    (folder / "P06.json").write_bytes((folder / "P00.json").read_bytes())
    for operation in ("version", "download"):
        with pytest.raises(Problem) as caught:
            app.read("/api/projects/" + operation, {"id": [CIRCLE], "pick": ["P06"]})
        assert caught.value.status == 409
    # Recomputing a local digest does not make an edited projection public.
    history.store(folder, history.load(folder) | {"extra": "private"})
    with pytest.raises(Problem) as caught:
        app.read("/api/projects/run", {"id": [CIRCLE]})
    assert caught.value.status == 409


@pytest.mark.parametrize("key, limit", [(CIRCLE, 60), (DELIVERY, 40)])
def test_public_starter_uses_only_reviewed_p00_and_new_draft(app, key, limit):
    record = app.read("/api/projects/run", {"id": [key]})
    p00 = app.read("/api/projects/version", {"id": [key], "pick": ["P00"]})
    draft = app.write("/api/projects/inspect", {"reuse": key})
    assert draft["reused"] and draft["reuse"]["limit"] == limit
    assert draft["reuse"]["strategy"] == record["strategy"]
    assert draft["config"]["targets"] == record["config"]["targets"]
    assert all(draft["files"][k] == v for k, v in p00["sources"].items())
    assert not set(draft["files"]) & {"judge.py", "test.json", "dev.json"}
    assert not draft.keys() & {
        "events",
        "baseline",
        "testReport",
        "receipt",
        "selftest",
    }
    assert app.projects.pending is None
    assert (
        app.write("/api/projects/inspect", {"reuse": key})["snapshot"]
        != draft["snapshot"]
    )
    assert app.read("/api/projects/run", {"id": [key]}) == record


def test_pinning_completed_project_checks_original_and_is_local(tmp_path):
    app = Workspace(tmp_path / "repo", tmp_path / "data", None)
    source = history.BUNDLED / "32a8ed3cee64408787c85da44c5f2b09"
    local = app.projects.root / source.name
    shutil.copytree(source, local)
    record = history.load(local)
    key = "project:" + source.name

    def update(action):
        return app.write("/api/catalog", {"key": key, "action": action})

    for status in ("running", "stopped", "failed", "blocked", "interrupted"):
        history.store(local, record | {"status": status})
        with pytest.raises(Problem, match="已完成"):
            update("feature")
    history.store(local, record)
    assert update("feature") == {"ok": True}
    app.close()
    app = Workspace(tmp_path / "repo", tmp_path / "data", None)
    assert app.read("/api/projects/state", {})["catalog"][key]["featured"]
    update("unfeature")
    assert not app.read("/api/custom/state", {})["catalog"][key]["featured"]
    assert history.load(local) == record
    update("delete")
    with pytest.raises(Problem, match="已完成"):
        update("feature")
    update("restore")
    (local / "P00.json").unlink()
    with pytest.raises(Problem, match="已完成"):
        update("feature")
    rows = app.read("/api/projects/state", {})["records"]
    assert not next(r for r in rows if r["id"] == source.name)["canFeature"]
    app.close()
