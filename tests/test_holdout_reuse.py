import shutil

from algo_rsi.agent import routing
from algo_rsi.custom import audit
from algo_rsi.custom.strategy import PRESETS
from algo_rsi.custom.workspace import samples
from algo_rsi.projects import history, search
from algo_rsi.server import Workspace


def test_project_plan_counts_real_and_offline_vrptw_once_each(tmp_path, monkeypatch):
    monkeypatch.setattr(routing, "randbits", lambda _: 2)
    real = "32a8ed3cee64408787c85da44c5f2b09"
    offline = "9b3ff75ca0696cec62c8272047fe077c"
    record = history.load(history.BUNDLED / real)
    assert history.load(history.BUNDLED / offline)["testHash"] == record["testHash"]
    app = Workspace(tmp_path / "repo", tmp_path / "history", None)
    # A local copy of the bundled run must not count as a new use.
    folder = app.projects.root / real
    folder.mkdir(parents=True)
    shutil.copyfile(history.BUNDLED / real / "record.json", folder / "record.json")
    pending = app.projects.root / ("1" * 32)
    pending.mkdir()
    history.store(
        pending, record | {"id": pending.name, "status": "running", "testReport": None}
    )
    files = history.snapshot(history.BUNDLED / real, record)
    monkeypatch.setattr(search.task, "score", lambda *_: record["baseline"])
    metadata = app.write("/api/projects/inspect", {"files": files})
    request = {
        "trusted": True,
        "config": record["config"],
        "snapshot": metadata["snapshot"],
        "strategy": PRESETS["quick"],
        "limit": 2,
    }
    first = app.write("/api/projects/plan", request)
    assert first["holdoutReuse"] == {"count": 2, "scope": "project"}
    second = app.write("/api/projects/plan", request)
    assert second["holdoutReuse"] == first["holdoutReuse"]
    assert second["token"] == first["token"]
    assert "holdoutReuse" not in app.projects.pending[2]

    # A newly recorded review of the same set becomes visible on the next plan.
    history.store(pending, record | {"id": pending.name})
    third = app.write("/api/projects/plan", request)
    assert third["holdoutReuse"]["count"] == 3
    assert third["token"] == first["token"]


def test_upload_plan_counts_archive_and_distinct_recorded_assessments(
    tmp_path, monkeypatch
):
    monkeypatch.setattr(routing, "randbits", lambda _: 2)
    app = Workspace(tmp_path / "repo", tmp_path / "history", None)
    inputs = samples()["sample"]
    evidence = audit.supplement()
    inputs["testText"] = evidence["testText"]
    plan = app.write("/api/custom/plan", inputs)
    # The shipped independent assessment belongs to one archived experiment.
    assert plan["holdoutReuse"] == {"count": 1, "scope": "upload"}
    assert "holdoutReuse" not in app.uploads.pending[1]
    for key, review in (
        (evidence["id"], evidence["assessment"]),
        ("2" * 32, {"passed": False, "reason": "sealed"}),
        ("3" * 32, evidence["assessment"] | {"passed": False}),
        ("4" * 32, {"passed": False, "reason": "failed"}),
    ):
        folder = app.uploads.root / key
        folder.mkdir(parents=True)
        audit.save(
            folder,
            {
                "id": key,
                "status": "completed",
                "events": [],
                "testSha256": plan["testSha256"],
                "generalization": review,
            },
        )
    current = app.write("/api/custom/plan", inputs)
    assert current["holdoutReuse"] == {"count": 2, "scope": "upload"}
    assert current["token"] == plan["token"]
    # A frozen experiment whose assessment raised has still used the test set.
    failed = audit.load(folder)
    audit.save(folder, failed | {"frozen": "P02"})
    assert app.write("/api/custom/plan", inputs)["holdoutReuse"]["count"] == 3
    no_holdout = {
        key: value for key, value in inputs.items() if not key.startswith("test")
    }
    assert app.write("/api/custom/plan", no_holdout)["holdoutReuse"] is None
