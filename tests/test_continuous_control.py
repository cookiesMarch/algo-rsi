"""Exercise the real queue, CLI boundary and replay without external requests."""

import json
from hashlib import sha256

import pytest
from openevolve.process_parallel import ProcessParallelController
from test_project_search import TASK, app, inspect_and_plan  # noqa: F401

from algo_rsi.custom.strategy import PRESETS
from algo_rsi.projects import continuous_control, history, search


@pytest.mark.parametrize(
    ("condition", "expected", "calls"),
    [
        ("calls", "calls", 8),
        ("target", "target", 2),
        ("stop", "manual", 1),
        ("patience", "patience", 4),
        ("iterations", "iterations", 2),
    ],
)
def test_continuous_submission_and_stop(
    app,  # noqa: F811
    tmp_path,
    monkeypatch,
    condition,
    expected,
    calls,
):
    epochs, grants = [], []
    original = ProcessParallelController.run_evolution
    consume = continuous_control.NativeJournal.consume

    async def run(self, *args, **kwargs):
        epochs.append(kwargs["max_iterations"])
        return await original(self, *args, **kwargs)

    def activate(slots, i, result):
        grant = slots.folder / f"P{i:02d}" / "grant.json"
        assert grant.parent.name == f"P{i:02d}" and grant not in grants
        assert not (grant.parent.parent / "grant.json").exists()
        grant_data = json.loads(grant.read_bytes())
        assert grant_data["id"] == grant.parent.name
        assert "projectSampling" in grant_data and "prompt" not in grant_data
        assert len(grant_data["promptSha256"]) == 64
        grants.append(grant)
        consume(slots, i, result)
        if condition == "stop" and i == 1:
            assert app.write("/api/projects/stop", {"id": app.projects.active}) == {
                "ok": True
            }

    monkeypatch.setattr(ProcessParallelController, "run_evolution", run)
    monkeypatch.setattr(continuous_control.NativeJournal, "consume", activate)
    strategy = PRESETS["quick"] | {
        "qualitySearch": True,
        "searchMode": "adaptive",
        "islands": 2,
        "exploration": 0,
        "exploitation": 100,
        "weighted": 0,
        "migrationInterval": 1,
        "migrationRate": 20,
        "target": 7 if condition == "target" else None,
        "patience": 1 if condition == "patience" else 0,
        "iterations": 1 if condition == "iterations" else 10,
    }
    if condition == "patience":
        fake = tmp_path / "fake"
        fake.write_text(
            fake.read_text().replace(
                "if i==3:",
                'if i==4: edits={k:v.replace("4","-1") for k,v in edits.items()}\n    if i==3:',
            )
        )
    request = inspect_and_plan(app, limit=8, strategy=strategy)
    run = app.write("/api/projects/start", request | {"confirmLimit": 8})
    app.projects.worker.join(timeout=30)
    folder = app.projects.folder(run["id"])
    record = history.load(folder)
    assert record["controllerPolicy"] == "continuous-2"
    assert record["stopReason"] == expected
    assert epochs == [8] and len(grants) == len(record["events"]) == calls
    assert len((tmp_path / "models").read_text().splitlines()) == calls
    for i, e in enumerate(record["events"], 1):
        assert e["selectionEvidence"]["sampledAfter"] == max(0, i - 2)
        assert e["island"] == 1 + (i - 1) % 2
        assert int(e["parent"][1:]) <= max(0, i - 2)
        assert e["parent"] not in {"P01", "P03"}
        assert not {"P01", "P03"}.intersection(e["elites"])
        sent = (tmp_path / (e["id"] + ".stdin")).read_text()
        assert sha256(sent.encode()).hexdigest() == e["promptSha256"]
        assert sent == history.select(folder, record, e["id"])["receipt"]["prompt"]
        data = json.loads(sent.splitlines()[-1])
        assert data["id"] == e["id"]
        assert all(int(m["id"][1:]) < i for m in data["researchContext"]["memories"])
    if condition == "calls":
        later = record["events"][3:]
        assert any(e["parent"] != "P00" for e in later)
        assert any(e["referenceIds"] for e in later)
        assert any(
            e["selectionEvidence"]["retainedMigrationsAfterPreviousAttempt"]
            for e in later
        )
    assert search.verify(folder) == {"verified": True}
    record["events"][-1]["selectionEvidence"]["sampledAfter"] += 1
    history.store(folder, record)
    with pytest.raises(ValueError):
        search.verify(folder)


@pytest.mark.parametrize("sent", [True, False, "partial"])
@pytest.mark.parametrize("cutoff", [True, False])
def test_continuous_interruption_boundary(
    app,  # noqa: F811
    tmp_path,
    monkeypatch,
    sent,
    cutoff,
):
    import time

    original = continuous_control.NativeJournal.consume

    def interrupt(journal, i, result):
        assert i == 1
        path = journal.folder / "P01"
        if sent == "partial":
            (path / "receipt.json").unlink()
            (path / "tmpreceipt").write_bytes(b'{"partial":')
        if cutoff:
            time.sleep(max(0, journal.deadline - time.monotonic()))
            return original(journal, i, result)
        raise RuntimeError("controller interrupted")

    def before_grant(journal, admit, reserved):
        if cutoff:
            time.sleep(max(0, journal.deadline - time.monotonic()))
            return
        raise RuntimeError("controller interrupted")

    if sent:
        monkeypatch.setattr(continuous_control.NativeJournal, "consume", interrupt)
    else:
        monkeypatch.setattr(continuous_control.NativeJournal, "allow", before_grant)
    strategy = PRESETS["quick"] | {
        "searchMode": "adaptive",
        "qualitySearch": True,
        "seconds": 5 if cutoff else 0,
    }
    request = inspect_and_plan(app, limit=2, strategy=strategy)
    run = app.write("/api/projects/start", request)
    app.projects.worker.join(timeout=20)
    folder = app.projects.folder(run["id"])
    record = history.load(folder)
    assert record["stopReason"] == ("time" if cutoff else "engine_error")
    assert record["best"] == "P00"
    assert len(record["events"]) == int(bool(sent))
    assert (tmp_path / "models").exists() == bool(sent)
    if sent:
        (event,) = record["events"]
        assert event["verdict"] == ("deadline" if cutoff else "interrupted")
        assert not event["hasVersion"]
        receipt = history.select(folder, record, "P01")["receipt"]
        if sent == "partial":
            assert receipt is None
        else:
            assert receipt["prompt"] == (tmp_path / "P01.stdin").read_text()
    if cutoff:
        assert search.verify(folder) == {"verified": True}


@pytest.mark.parametrize("direction", ["max", "min"])
def test_native_refill_and_feedback_do_not_wait_for_slow_first_job(
    direction,
    app,  # noqa: F811
    tmp_path,
    monkeypatch,
):
    monkeypatch.setenv("ALGO_RSI_CANDIDATE_WORKERS", "2")
    cli = tmp_path / "fake"
    cli.write_text(
        cli.read_text().replace(
            "if i==1:",
            """import os,time
base=pathlib.Path(__file__).parent
def mark(label):
    (base/(str(i)+label)).write_text(json.dumps([os.getpid(), time.monotonic()]))
mark(".start")
if i==1:
    for _ in range(500):
        if (base/"5.start").exists():break
        time.sleep(.01)
    time.sleep(.1)
mark(".end")
if i==-1:""",
        )
    )
    strategy = PRESETS["quick"] | {
        "qualitySearch": True,
        "searchMode": "adaptive",
        "islands": 2,
        "exploration": 0,
        "exploitation": 100,
        "weighted": 0,
    }
    if direction == "min":
        monkeypatch.setitem(
            TASK,
            "score.py",
            TASK["score.py"]
            .replace("score=run", "score=6-run")
            .replace('"max"', '"min"'),
        )
    strategy["target"] = 100 if direction == "max" else -100
    request = inspect_and_plan(
        app,
        config={"direction": direction, "goal": direction},
        limit=8,
        strategy=strategy,
    )
    run = app.write("/api/projects/start", request | {"confirmLimit": 8})
    app.projects.worker.join(timeout=30)
    folder = app.projects.folder(run["id"])
    record = history.load(folder)
    assert record.get("candidateWorkers") == 2
    assert record["stopReason"] == "calls", record["reason"]
    events = record["events"]
    assert len(events) == 8

    def stamp(k):
        return json.loads((tmp_path / k).read_text())[1]

    assert stamp("2.end") < stamp("5.start") < stamp("1.end")
    assert events[1]["dispatchedAfter"] == 0
    assert events[1]["verdict"] == "promoted" and events[1]["commitOrder"] == 1
    assert events[0]["commitOrder"] > 1
    # P03 was prefetched before P02 published. Its *actual* stdin now
    # contains the scoped winning change, while its parent stays P00.
    third = events[2]
    assert third["selectionEvidence"]["sampledAfter"] == 0
    assert third["parent"] == "P00"
    payload = json.loads((tmp_path / "P03.stdin").read_text().splitlines()[-1])
    patch = payload["researchContext"]["developmentPatch"]
    assert patch["afterSampling"] and patch["id"] == "P02"
    assert "return payload + bonus() + 2" in json.dumps(patch)
    assert third["dispatchReference"]["mechanismSha256"] == [
        group["sha256"] for group in patch["mechanisms"]
    ]
    assert events[4]["selectionEvidence"]["sampledAfter"] == 1
    assert events[4]["island"] == events[1]["island"]
    assert "P02" in {events[4]["parent"], *events[4]["referenceIds"]}
    assert "P02" in (tmp_path / "P05.stdin").read_text()
    assert "P01" not in (tmp_path / "P05.stdin").read_text()
    for row in events:
        text = (tmp_path / (row["id"] + ".stdin")).read_text()
        assert history.select(folder, record, row["id"])["receipt"]["prompt"] == text
        assert json.loads(text.splitlines()[-1])["id"] == row["id"]
    monkeypatch.delenv("ALGO_RSI_CANDIDATE_WORKERS")
    assert search.verify(folder) == {"verified": True}


@pytest.mark.parametrize(
    "condition", ["stop", "unreleased", "deadline", "error", "duplicate"]
)
def test_pair_boundaries(app, tmp_path, monkeypatch, condition):  # noqa: F811
    import time

    monkeypatch.setenv("ALGO_RSI_CANDIDATE_WORKERS", "2")
    cli = tmp_path / "fake"
    cli.write_text(
        cli.read_text().replace(
            "if i==1:",
            """
import time
if i==2: edits={k:v.replace('2','1') for k,v in edits.items()}
time.sleep(.2)
if i==-1:""",
        )
    )
    native = continuous_control.NativeJournal
    consume = native.consume

    def stop():
        app.write("/api/projects/stop", {"id": app.projects.active})

    def observe(pool, i, result):
        if pool.db.completed == 0:
            if condition == "error":
                raise RuntimeError("controller error")
            if condition == "deadline":
                time.sleep(max(0, pool.deadline - time.monotonic()))
            if condition == "stop":
                stop()
        consume(pool, i, result)

    monkeypatch.setattr(native, "consume", observe)
    if condition == "unreleased":
        publish = search.Trial.publish_grant

        def cancel(trial, *args):
            stop()
            publish(trial, *args)

        monkeypatch.setattr(search.Trial, "publish_grant", cancel)
    strategy = PRESETS["quick"] | {
        "qualitySearch": True,
        "searchMode": "adaptive",
        "seconds": 5 if condition == "deadline" else 0,
    }
    req = inspect_and_plan(app, limit=4, strategy=strategy)
    run = app.write("/api/projects/start", req)
    app.projects.worker.join(timeout=20)
    folder = app.projects.folder(run["id"])
    record = history.load(folder)
    events = record["events"]
    assert record["stopReason"] == {
        "deadline": "time",
        "error": "engine_error",
        "duplicate": "calls",
    }.get(condition, "manual")
    if condition == "unreleased":
        assert not events and not (tmp_path / "models").exists()
    else:
        assert (
            len(events)
            == len((tmp_path / "models").read_text().splitlines())
            == (4 if condition == "duplicate" else 2)
        )
        for event in events:
            receipt = history.select(folder, record, event["id"])["receipt"]
            assert (
                receipt["prompt"] == (tmp_path / (event["id"] + ".stdin")).read_text()
            )
        if condition in {"deadline", "error"}:
            assert record["best"] == "P00"
            assert {e["verdict"] for e in events} == {
                "deadline" if condition == "deadline" else "interrupted"
            }
        else:
            assert "duplicate" in [event["verdict"] for event in events[:2]]
            assert all(
                e["id"] not in record["elites"]
                for e in events
                if e["verdict"] == "duplicate"
            )
    if condition != "error":
        assert search.verify(folder) == {"verified": True}


@pytest.mark.parametrize("condition", ["quota", "target", "interruption", "min_target"])
def test_running_sibling_receipt(app, tmp_path, monkeypatch, condition):  # noqa: F811
    """A fast worker closes admission while the second CLI is still running."""
    import os
    import time

    monkeypatch.setenv("ALGO_RSI_CANDIDATE_WORKERS", "2")
    cli = tmp_path / "fake"
    cli.write_text(
        cli.read_text().replace(
            "if i==1:",
            f"""
import os,time
marker=pathlib.Path(__file__).with_name("cli2.pid")
if i==2:
    marker.write_text(str(os.getpid()))
    time.sleep(.8)
if i==1:
    for _ in range(200):
        if marker.exists():break
        time.sleep(.01)
    if {condition == "quota"}:
        print("usage limit", file=sys.stderr)
        sys.exit(1)
if i==-1:""",
        )
    )
    original = continuous_control.NativeJournal.consume

    def observe(journal, i, result):
        if i == 1 and condition == "interruption":
            assert not (journal.folder / "P02" / "receipt.json").exists()
            raise RuntimeError("controller interrupted before sibling receipt")
        if i == 2 and condition == "quota":
            time.sleep(max(0, journal.deadline - time.monotonic()))
        original(journal, i, result)

    monkeypatch.setattr(continuous_control.NativeJournal, "consume", observe)
    strategy = PRESETS["quick"] | {
        "qualitySearch": True,
        "searchMode": "adaptive",
        "seconds": 5 if condition == "quota" else 0,
        "target": 4 if condition == "target" else None,
    }
    cfg = None
    if condition == "min_target":
        monkeypatch.setitem(
            TASK,
            "score.py",
            TASK["score.py"]
            .replace("score=run", "score=6-run")
            .replace('"max"', '"min"'),
        )
        cfg = {"direction": "min", "goal": "minimize"}
        strategy["target"] = 2
    request = inspect_and_plan(app, config=cfg, limit=4, strategy=strategy)
    run = app.write("/api/projects/start", request)
    app.projects.worker.join(timeout=15)
    folder = app.projects.folder(run["id"])
    record = history.load(folder)
    if condition == "min_target":
        condition = "target"
    assert record["stopReason"] == (
        "engine_error" if condition == "interruption" else condition
    ), record["reason"]
    assert (
        len(record["events"])
        == len((tmp_path / "models").read_text().splitlines())
        == 2
    )
    assert (
        record["events"][1]["verdict"]
        == {"target": "superseded", "interruption": "interrupted", "quota": "deadline"}[
            condition
        ]
    )
    assert (
        history.select(folder, record, "P02")["receipt"]["prompt"]
        == (tmp_path / "P02.stdin").read_text()
    )
    with pytest.raises(ProcessLookupError):
        os.kill(int((tmp_path / "cli2.pid").read_text()), 0)
    if condition != "interruption":
        assert search.verify(folder) == {"verified": True}


def test_infeasible_zero_fitness_never_triggers_min_target(app, tmp_path, monkeypatch):  # noqa: F811
    monkeypatch.setenv("ALGO_RSI_CANDIDATE_WORKERS", "2")
    cli = tmp_path / "fake"
    cli.write_text(cli.read_text().replace("if i==1:", "if i==-1:"))
    strategy = PRESETS["quick"] | {
        "qualitySearch": True,
        "searchMode": "adaptive",
        "target": 2,
    }
    monkeypatch.setitem(
        TASK,
        "score.py",
        TASK["score.py"]
        .replace('"max"', '"min"')
        .replace('"valid":True', '"valid":score==3'),
    )
    request = inspect_and_plan(
        app, config={"direction": "min", "goal": "minimize"}, limit=4, strategy=strategy
    )
    run = app.write("/api/projects/start", request)
    app.projects.worker.join(timeout=15)
    folder = app.projects.folder(run["id"])
    r = history.load(folder)
    assert r["stopReason"] == "calls" and r["best"] == "P00" and len(r["events"]) == 4
    assert r["events"][0]["verdict"] == "invalid_candidate"
    assert all(e["parent"] == "P00" and e["elites"] == ["P00"] for e in r["events"])
    assert search.verify(folder) == {"verified": True}


def test_receipt_validation_crossing_cutoff_replays(app, tmp_path, monkeypatch):  # noqa: F811
    cli = tmp_path / "fake"
    cli.write_text(cli.read_text().replace("if i==1:", "if i==-1:"))
    clock = continuous_control.monotonic
    original = search.Trial.check_receipt

    def check_receipt(trial, start, prompt, receipt):
        original(trial, start, prompt, receipt)
        if not trial.replay:
            monkeypatch.setattr(continuous_control, "monotonic", lambda: clock() + 20)

    monkeypatch.setattr(search.Trial, "check_receipt", check_receipt)
    strategy = PRESETS["quick"] | {
        "qualitySearch": True,
        "searchMode": "adaptive",
        "seconds": 10,
    }
    request = inspect_and_plan(app, limit=2, strategy=strategy)
    run = app.write("/api/projects/start", request)
    app.projects.worker.join(timeout=15)
    folder = app.projects.folder(run["id"])
    r = history.load(folder)
    (event,) = r["events"]
    assert event["elapsed"] < 10 <= r["elapsed"] and event["verdict"] == "promoted"
    assert r["stopReason"] == "time" and search.verify(folder) == {"verified": True}


def _hold_second_until_publication(grant, function, arguments):
    import time

    if grant.parent.name == "P02":
        deadline = time.monotonic() + 8
        while not (grant.parent.parent / "published").exists():
            if time.monotonic() > deadline:
                raise TimeoutError("missing publication")
            time.sleep(0.01)
    return continuous_control._execute(grant, function, arguments)


def test_target_fences_granted_but_not_sent_sibling(
    app,  # noqa: F811
    tmp_path,
    monkeypatch,
):
    import time

    monkeypatch.setenv("ALGO_RSI_CANDIDATE_WORKERS", "2")
    fake = tmp_path / "fake"
    fake.write_text(
        fake.read_text().replace(
            "if i==1:",
            """
import time
for _ in range(400):
    if pathlib.Path(__file__).with_name('granted').exists(): break
    time.sleep(.01)
if i==-1:""",
        )
    )
    monkeypatch.setattr(continuous_control, "_execute", _hold_second_until_publication)
    original = search.Trial.publish_grant
    save = history.store
    grants = []

    def publish(trial, i, slots, path, *args):
        original(trial, i, slots, path, *args)
        if i == 2:
            grants.append(path)
            (tmp_path / "granted").touch()

    seals = []

    def observe(folder, record):
        save(folder, record)
        if grants and not seals and record.get("best") == "P01":
            root = grants[0].parent
            seals.append((root / "closed").exists())
            (root / "published").touch()
            time.sleep(0.25)

    monkeypatch.setattr(search.Trial, "publish_grant", publish)
    monkeypatch.setattr(history, "store", observe)
    strategy = PRESETS["quick"] | {
        "qualitySearch": True,
        "searchMode": "adaptive",
        "target": 4,
    }
    run = app.write(
        "/api/projects/start", inspect_and_plan(app, limit=4, strategy=strategy)
    )
    app.projects.worker.join(timeout=20)
    folder = app.projects.folder(run["id"])
    record = history.load(folder)
    assert seals == [True]
    assert record["stopReason"] == "target"
    assert [row["id"] for row in record["events"]] == ["P01"]
    assert len((tmp_path / "models").read_text().splitlines()) == 1
    assert not (tmp_path / "P02.stdin").exists()
    assert search.verify(folder) == {"verified": True}
