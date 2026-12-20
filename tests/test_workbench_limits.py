"""Local CLI doubles. No real provider or workspace."""

import sys
import time
from threading import Event, Thread

import pytest
from test_project_search import app, inspect_and_plan  # noqa: F401

from algo_rsi import concurrency
from algo_rsi.custom.strategy import PRESETS
from algo_rsi.projects import history, search
from algo_rsi.server import Problem

LIMITS = "/api/concurrency"
START = "/api/projects/start"
STOP = "/api/projects/stop"


def wait_for(condition, timeout=10):
    end = time.monotonic() + timeout
    while not condition():
        assert time.monotonic() < end
        time.sleep(0.02)


def test_limits_live_decrease_and_cancel(tmp_path):
    root = tmp_path / "limits"
    values = concurrency.read(root)
    assert values == {"experiments": 2, "proposals": 4, "solves": 2}
    for v in (True, 0, 9, 1.5, "2"):
        with pytest.raises(ValueError):
            concurrency.update(root, values | {"solves": v})
    quit = Event()
    admitted = []

    def probe():
        with concurrency.slot(root, "solves", cancelled=quit.is_set) as ok:
            admitted.append(ok)

    with concurrency.slot(root, "solves"):
        concurrency.update(root, values | {"solves": 1})
        t = Thread(target=probe)
        t.start()
        t.join(0.15)
        assert t.is_alive()
        quit.set()
        t.join(1)
    assert admitted == [False]
    assert concurrency.read(root)["solves"] == 1


@pytest.mark.skipif(sys.platform != "darwin", reason="macOS sandbox")
@pytest.mark.parametrize("continuous", [False, True])
def test_stop_only_its_own_request(app, tmp_path, continuous):  # noqa: F811
    cli = tmp_path / "fake"
    cli.write_text(
        cli.read_text().replace(
            "prompt=sys.stdin.read()",
            """import time
time.sleep(30)
prompt=sys.stdin.read()""",
        )
    )
    strategy = PRESETS["quick"] | {"iterations": 2}
    if continuous:
        strategy.update(qualitySearch=True, searchMode="adaptive")

    def plan():
        return inspect_and_plan(app, limit=2, strategy=strategy)

    def calls():
        p = tmp_path / "models"
        return len(p.read_text().splitlines()) if p.exists() else 0

    limits = app.read(LIMITS, {})["limits"]
    with pytest.raises(Problem):
        app.write(LIMITS, limits | {"proposals": False})
    app.write(LIMITS, limits | {"proposals": 1})
    a = app.write(START, plan())
    first = app.projects.worker
    try:
        wait_for(calls)
        b = app.write(START, plan())
        second = app.projects.worker
        third = plan()
        state = app.read("/api/projects/state", {})
        assert state["activeIds"] == [a["id"], b["id"]]
        with pytest.raises(Problem, match="并行实验"):
            app.write(START, third)
        wait_for(lambda: history.load(app.projects.folder(b["id"]))["events"])
        assert calls() == 1
        app.write(STOP, a)
        first.join(4)
        assert not first.is_alive()
        wait_for(lambda: calls() >= 2)
        assert app.read(LIMITS, {})["activeIds"] == [b["id"]]
        assert (
            app.projects.read_record(app.projects.folder(b["id"]))["status"]
            == "running"
        )
        app.write(STOP, b)
        second.join(4)
        assert not second.is_alive()
        for run in (a, b):
            folder = app.projects.folder(run["id"])
            r = history.load(folder)
            assert (r["status"], r["stopReason"], r["best"]) == (
                "stopped",
                "manual",
                "P00",
            )
            assert [e["verdict"] for e in r["events"]] == ["cancelled"]
            assert search.verify(folder) == {"verified": True}
        assert not app.read(LIMITS, {})["activeIds"]
        cli.write_text(cli.read_text().replace("time.sleep(30)", "pass"))
        app.write(START, third)
        app.projects.worker.join(12)
        assert not app.read(LIMITS, {})["activeIds"]
    finally:
        for key in app.read(LIMITS, {})["activeIds"]:
            try:
                app.write(STOP, {"id": key})
            except Problem:
                pass
        app.close()


@pytest.mark.skipif(sys.platform != "darwin", reason="macOS sandbox")
def test_stop_during_sandbox_keeps_prior_best(app, tmp_path):  # noqa: F811
    import fcntl

    cli = tmp_path / "fake"
    cli.write_text(
        cli.read_text().replace(
            "if i==1:",
            """if i==2:
    edits["helper.py#module"]="def bonus():\\n    while True: pass\\n"
if False:""",
        )
    )
    plan = inspect_and_plan(
        app,
        config={"guards": {}},
        limit=2,
        strategy=PRESETS["quick"]
        | {"qualitySearch": True, "searchMode": "adaptive", "iterations": 2},
    )
    run = app.write(START, plan)
    folder = app.projects.folder(run["id"])

    def solving():
        path = app.data / "concurrency" / "solves-0"
        if not (tmp_path / "P02.stdin").exists() or not path.exists():
            return False
        with path.open("rb") as handle:
            try:
                fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                return True
        return False

    try:
        wait_for(solving)
        time.sleep(0.25)
        assert solving()
        start = time.monotonic()
        app.write(STOP, run)
        app.projects.worker.join(3)
        print("stop to release:", time.monotonic() - start)
        r = history.load(folder)
        assert (r["status"], r["stopReason"], r["best"]) == ("stopped", "manual", "P01")
        assert [e["verdict"] for e in r["events"]] == ["promoted", "cancelled"]
        assert history.select(folder, r, "P02")["receipt"]["status"] == "ok"
        assert search.verify(folder) == {"verified": True}
    finally:
        app.close()
