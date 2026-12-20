"""Operate the loopback API on a disposable checkout, never a live model."""

import json
from http.client import HTTPConnection
from threading import Event, Thread

import pytest

from algo_rsi import experiment
from algo_rsi.server import Problem, Workspace, serve
from vrptw.adapter import GOAL

pytest_plugins = ("test_delivery",)


@pytest.fixture
def api(repo):
    with serve(repo, repo.with_suffix(".data"), None, 0) as server:
        thread = Thread(target=server.serve_forever, kwargs={"poll_interval": 0.01})
        thread.start()

        def call(path, payload=None, **headers):
            client = HTTPConnection(*server.server_address, timeout=10)
            if payload is None:
                client.request("GET", path, headers=headers)
            else:
                headers.setdefault("Origin", f"http://127.0.0.1:{server.server_port}")
                headers.setdefault("Content-Type", "application/json")
                client.request("POST", path, json.dumps(payload), headers=headers)
            response = client.getresponse()
            if response.getheader("Content-Type", "").startswith("text/html"):
                return response.status, response.read()
            return response.status, json.loads(response.read())

        try:
            yield call
        finally:
            server.shutdown()
            thread.join()


PLAN = {
    "scenario": "vrptw",
    "description": "配送计划",
    "goal": GOAL,
    "mode": "fixture",
    "checkProbe": True,
    "limit": 3,
}


def test_same_origin_and_known_paths_only(api):
    assert api("/api/state")[0] == 200
    assert api("/api/state", Host="example.invalid")[0] == 403
    assert api("/api/plan", PLAN, Origin="https://example.invalid")[0] == 403
    assert api("/api/plan", PLAN, **{"Content-Type": "text/plain"})[0] == 403
    assert api("/../pyproject.toml")[0] == 404
    assert api("/api/run?id=../folder")[0] == 404
    assert api("/api/plan", dict(PLAN, path="/tmp"))[0] == 400


def test_only_current_valid_plan_can_launch_once(api, monkeypatch):
    for args in [dict(PLAN, checkProbe=False), dict(PLAN, goal="更快")]:
        code, plan = api("/api/plan", args)
        assert code == 200 and not plan["plan"]["valid"]
        assert (
            api("/api/start", {"confirm": plan["token"], "ticket": plan["ticket"]})[0]
            == 409
        )

    entered, done = Event(), Event()

    def suspended(root, folder, draft, *, confirm):
        assert draft["mode"] == "fixture" and confirm == draft["token"]
        entered.set()
        done.wait(timeout=3)

    monkeypatch.setattr(experiment, "run", suspended)
    _, plan = api("/api/plan", PLAN)
    valid = {"confirm": plan["token"], "ticket": plan["ticket"]}
    assert api("/api/start", dict(valid, confirm=""))[0] == 409
    code, result = api("/api/start", valid)
    try:
        assert code == 200 and entered.wait(timeout=1)
        assert api("/api/start", valid)[0] == 409
        assert api("/api/state")[1]["active"] == result["id"]
    finally:
        done.set()


def test_replay_can_only_be_read(repo):

    replay = repo.with_suffix(".replay")
    draft = experiment.prepare(repo, GOAL, limit=1)
    experiment.run(repo, replay, draft, confirm=draft["token"])
    app = Workspace(repo, repo.with_suffix(".history"), replay)
    assert app.read("/api/run", {"id": ["demo"]})["status"] == "rejected"
    for path in ("suggest", "stop", "review"):
        with pytest.raises(Problem, match="只读"):
            app.write("/api/" + path, {"id": "demo"})
    assert app.write("/api/verify", {"id": "demo"})["verified"]


def test_proposal_limit_and_selected_source_are_bound_to_plan(api):
    code, project = api("/api/project", {"scenario": "vrptw"})
    assert code == 200 and project["target"]["symbol"] == "priority"
    for limit in (1, 3, 4):
        code, draft = api("/api/plan", dict(PLAN, mode="codex", limit=limit))
        assert code == 200 and draft["limit"] == limit
        assert draft["project"] == project
    assert api("/api/plan", dict(PLAN, limit=5))[0] == 400


def test_replay_cannot_reappear_under_writable_history_alias(repo):

    data = repo.with_suffix(".data")
    replay = data / ("a" * 32)
    replay.mkdir(parents=True)
    (replay / "experiment.json").write_text('{"runId":"a","mode":"codex"}')
    app = Workspace(repo, data, replay)
    assert app.read("/api/state", {})["records"] == ["demo"]


def test_malformed_sibling_does_not_hide_history(repo):

    data = repo.with_suffix(".data")
    damaged = data / ("b" * 32)
    damaged.mkdir(parents=True)
    (damaged / "experiment.json").write_text("{")
    app = Workspace(repo, data, None)
    index = app.read("/api/state", {})
    assert index["records"] == []
    assert damaged.name in index["errors"]


def test_server_lock_outlives_a_blocked_run(repo, monkeypatch):
    import fcntl

    data = repo.with_suffix(".runs")
    entered, finish, closing = Event(), Event(), Event()

    def wait_for_release(*args, **kwargs):
        entered.set()
        finish.wait(timeout=10)

    monkeypatch.setattr(experiment, "run", wait_for_release)

    def launch_then_close():
        with serve(repo, data, None, 0) as server:
            app = server.workspace
            session = app.write("/api/plan", PLAN)
            app.write(
                "/api/start", {"ticket": session["ticket"], "confirm": session["token"]}
            )
            assert entered.wait(timeout=3)
            closing.set()

    controller = Thread(target=launch_then_close)
    controller.start()
    try:
        assert closing.wait(timeout=4)
        controller.join(timeout=0.2)
        with (data / ".server").open("ab") as handle, pytest.raises(BlockingIOError):
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        assert controller.is_alive()
    finally:
        finish.set()
        controller.join(timeout=4)
    assert not controller.is_alive()
    with serve(repo, data, None, 0) as reopened:
        assert reopened.workspace.read("/api/state", {})["active"] is None


def test_review_readiness_uses_current_checkout_without_rewriting_decision(repo):
    from test_delivery import git

    data = repo.with_suffix(".history")
    key = "f" * 32
    folder = data / key
    folder.mkdir(parents=True)
    draft = experiment.prepare(repo, GOAL, mode="codex")
    base = draft["project"]["sha"]
    (folder / "experiment.json").write_text(json.dumps(dict(draft, runId=key)))
    (folder / "events.jsonl").touch()
    (folder / "decision.json").write_text(
        json.dumps(
            {"status": "eligible", "eligible": True, "base": base, "reason": "passed"}
        )
    )
    app = Workspace(repo, data, None)
    original = app.read("/api/run", {"id": [key]})
    assert not original.get("reviewBlocked")
    (repo / "note.txt").write_text("local change")
    assert app.read("/api/run", {"id": [key]})["reviewBlocked"]
    git(repo, "add", "note.txt")
    git(repo, "commit", "-qm", "new HEAD")
    changed = app.read("/api/run", {"id": [key]})
    assert "基线" in changed["reviewBlocked"]
    assert changed["decision"] == original["decision"]


def test_registered_project_selects_source_and_replaces_pending_ticket(api):
    projects = api("/api/state")[1]["projects"]
    item = next(p for p in projects if p["id"] == "vrptw")
    assert item["target"] == "vrptw/priority.py"
    assert item["evaluator"] == "vrptw.adapter.evaluate"
    code, project = api("/api/project", {"scenario": "vrptw"})
    assert code == 200 and project["target"]["path"] == item["target"]
    _, draft = api("/api/plan", PLAN)
    assert api("/api/project", {"scenario": "vrptw"})[0] == 200
    assert (
        api("/api/start", {"ticket": draft["ticket"], "confirm": draft["token"]})[0]
        == 409
    )
    for body in [
        {"scenario": "../vrptw"},
        {"scenario": "vrptw", "evaluator": "unsafe"},
        {"scenario": "vrptw", "source": "return 0"},
    ]:
        assert api("/api/project", body)[0] == 400


def test_dataset_upload_rejects_unbound_and_oversized_payloads(api):
    status, error = api("/api/plan", dict(PLAN, dataset={"format": "csv", "text": "A"}))
    assert status == 400 and "不支持" in error["error"]
    status, error = api(
        "/api/plan", dict(PLAN, dataset={"format": "csv", "text": "A" * 65537})
    )
    assert status == 400 and "64 KiB" in error["error"]
    for dataset in [{"path": "/tmp/input.csv"}, {"format": "json", "text": 1}, None]:
        assert api("/api/plan", dict(PLAN, dataset=dataset))[0] == 400


def test_finished_experiment_verifies_during_another_run(repo, monkeypatch):
    data = repo.with_suffix(".history")
    app = Workspace(repo, data, None)
    completed = "a" * 32
    draft = experiment.prepare(repo, GOAL, limit=1)
    experiment.run(repo, data / completed, draft, confirm=draft["token"])
    entered, release = Event(), Event()

    def suspended(root, folder, plan, *, confirm):
        folder.mkdir()
        (folder / "experiment.json").write_text(json.dumps(plan))
        entered.set()
        release.wait(timeout=10)

    monkeypatch.setattr(experiment, "run", suspended)
    plan = app.write("/api/plan", PLAN)
    active = app.write(
        "/api/start", {"ticket": plan["ticket"], "confirm": plan["token"]}
    )["id"]
    try:
        assert entered.wait(timeout=2)
        assert app.write("/api/verify", {"id": completed})["verified"]
        with pytest.raises(Problem, match="请等"):
            app.write("/api/verify", {"id": active})
        with pytest.raises(Problem, match="请等"):
            app.write("/api/review", {"id": completed, "confirm": "x"})
    finally:
        release.set()
        app.close()


def test_slow_replay_does_not_block_active_controls(repo, monkeypatch):
    from concurrent.futures import ThreadPoolExecutor

    from algo_rsi.experiment.records import lock

    replay = repo.with_suffix(".replay")
    replay.mkdir()
    (replay / "decision.json").write_text("{}")
    (replay / "experiment.json").write_text('{"mode":"fixture","runId":"old"}')
    app = Workspace(repo, repo.with_suffix(".history"), replay)
    active = app.active = "b" * 32
    folder = app.data / active
    folder.mkdir()
    draft = experiment.prepare(repo, GOAL, limit=2)
    (folder / "experiment.json").write_text(json.dumps(dict(draft, runId="live")))
    for file in ("writer", "control", "events.jsonl"):
        (folder / file).touch()
    entered, release = Event(), Event()

    def slow_verify(root, directory):
        assert directory == replay
        entered.set()
        assert release.wait(timeout=10)
        return {"experiment": {"runId": "old"}}

    monkeypatch.setattr(experiment, "verify", slow_verify)
    with lock(folder / "writer"), ThreadPoolExecutor(max_workers=2) as pool:
        verifying = pool.submit(app.write, "/api/verify", {"id": "demo"})
        try:
            assert entered.wait(timeout=2)
            stopping = pool.submit(app.write, "/api/stop", {"id": active})
            assert stopping.result(timeout=2) == {"ok": True}
            assert (folder / "stop").exists()
            assert app.read("/api/state", {})["active"] == active
            assert not verifying.done()
        finally:
            release.set()
        assert verifying.result(timeout=2) == {"verified": True, "runId": "old"}


def test_explicit_attempt_policy_and_shared_bounds(api):
    limits = api("/api/state")[1]["limits"]
    assert limits == {"attempts": 50, "sourceBytes": 65536}
    assert api("/api/custom/state")[1]["limits"] == limits
    plan = dict(PLAN, mode="codex", policy="attempts", limit=12)
    code, response = api("/api/plan", plan)
    assert code == 200 and response["limit"] == 12
    assert response["policy"] == "attempts"
    for extra in ({}, {"confirmLimit": True}, {"confirmLimit": 11}):
        # Wrong confirmations never dispatch a worker.
        assert (
            api(
                "/api/start",
                {"ticket": response["ticket"], "confirm": response["token"], **extra},
            )[0]
            == 409
        )
    for bad in (0, 51, 1.5, True):
        assert api("/api/plan", dict(plan, limit=bad))[0] == 400
    for bad_policy in ("legacy", "", None, True):
        assert api("/api/plan", dict(plan, policy=bad_policy))[0] == 400
    assert api("/api/plan", dict(plan, mode="fixture", limit=2))[0] == 400


def test_examples_move_to_new_experiment_without_breaking_old_urls(api):
    assert api("/examples") == api("/projects")
    for url in (
        "/examples?record=demo",
        "/index.html?from=history&record=" + "a" * 32,
        "/examples?project=scheduling",
    ):
        status, body = api(url)
        assert status == 200 and b"app.js" in body
