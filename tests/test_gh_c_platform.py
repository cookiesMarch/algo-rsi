"""Offline checks for the registered ALNS plan and its immutable route evidence."""

import asyncio
import json
import sys
from contextlib import contextmanager
from hashlib import sha256

import pytest

from algo_rsi.agent import CodexAgent
from algo_rsi.projects import (
    gh_alns,
    gh_b,
    gh_c,
    gh_distance,
    history,
    scope,
    search,
    worker,
    workspace,
)
from algo_rsi.server import Problem, Workspace


@pytest.fixture
def project():
    files = scope.directory(gh_c.ROOT)
    return files, scope.manifest(files), json.loads(files["strategy.json"])["strategy"]


def _cases(label="mock", shift=0):
    customers = range(1, 1002)
    sections = [
        "NODE_COORD_SECTION\n"
        + "\n".join(f"{n} {n - 1 + shift if n > 1 else 0} 0" for n in customers),
        "TIME_WINDOW_SECTION\n" + "\n".join(f"{n} 0 10000" for n in customers),
        "DEMAND_SECTION\n" + "\n".join(f"{n} 0" for n in customers),
        "DEPOT_SECTION\n1",
    ]
    cases = []
    for i in range(6):
        name = f"{label}-{i}"
        head = (
            f"NAME: {name}\nDIMENSION: 1001\nEDGE_WEIGHT_TYPE: EUC_2D\n"
            "TYPE: VRPTW\nCAPACITY: 1\nVEHICLES: 2\nSERVICE_TIME: 0\n"
        )
        raw = head + "\n".join(sections)
        cases.append(
            {"name": name, "raw": raw, "sha256": sha256(raw.encode()).hexdigest()}
        )
    return cases


def _observation(routes, distance):
    return {
        "seed": 42,
        "iterations": 7,
        "routes": routes,
        "trace": [[10, distance, len(routes)]],
        "elapsed_ns": 500,
        "fixed_iterations": None,
    }


def _cases_for_development(files, cfg, *, test=False):
    assert not test, "the offline exercise must not open the holdout"
    return _cases()


def _run_with_evidence(row, source, deadline):
    split = (
        source is not None
        and "return extra + 0.1 * delay" in source
        and row["name"] == "mock-0"
    )
    routes = (
        [list(range(1, 501)), list(range(501, 1001))]
        if split
        else [list(range(1, 1001))]
    )
    observed = _observation(routes, 30000 if split else 20000)
    return gh_b._row(row, observed, judge=gh_c._judge())


def _cases_for_frozen_winner(files, cfg, *, test=False):
    return _cases("held", shift=10) if test else _cases()


def _run_with_improvement(row, source, deadline):
    if source is not None and "return extra + 0.1 * delay" in source:
        return _run_with_evidence(row, source, deadline)
    customers = list(range(1, 1001))
    distance = 20200 if row["name"].startswith("held-") else 20000
    if source is None:
        customers[1], customers[2] = customers[2], customers[1]
        distance += 20
    return gh_b._row(row, _observation([customers], distance), judge=gh_c._judge())


@pytest.fixture
def evidence(monkeypatch):
    monkeypatch.setattr(gh_b, "_cases", _cases_for_development)
    monkeypatch.setattr(gh_c, "check_environment", lambda: None)
    monkeypatch.setattr(gh_c, "_run", _run_with_evidence)


def test_c_preflight_binds_budget_and_reuses_its_own_baseline(
    project, evidence, monkeypatch
):
    files, config, strategy = project
    plan = search.prepare(files, config, strategy, 2000)
    assert plan["study"] == gh_c.SPEC
    assert plan["baseline"]["score"] == 0
    assert plan["baseline"]["baselineSource"] == gh_c.BASELINE_SOURCE
    assert len(plan["preview"]) == 7

    def no_solve(*args):
        pytest.fail("offline replay called a solver")

    monkeypatch.setattr(gh_c, "_run", no_solve)
    replay = search.prepare(
        files, config, strategy, 2000, replay_record=plan | {"mode": "codex"}
    )
    assert replay == plan
    payload = worker.prompt(
        config,
        plan["preview"],
        {"feedback": [{"id": "P01", "score": 1, "feedback": "private data"}]},
        native=True,
        read_only=plan["proposalContext"],
    )
    assert "ALNS" in payload
    assert all(
        text not in payload
        for text in (
            "judge.py",
            "test.json",
            "dev.json",
            "private data",
            "NODE_COORD_SECTION",
        )
    )
    assert list(json.loads(payload.splitlines()[-1])["feedback"][0]) == ["id", "score"]


def test_c_higher_cap_bound_to_frozen_input(project):
    files, config, strategy = project
    with pytest.raises(ValueError, match="1–2000"):
        search.prepare(files, config, strategy, 2001)
    with pytest.raises(ValueError, match="1–1000"):
        search.prepare(files | {"README.md": "altered"}, config, strategy, 2000)
    with pytest.raises(ValueError, match="1–1000"):
        search.prepare(files, config | {"guards": {}}, strategy, 2000)
    with pytest.raises(ValueError, match="600"):
        search.prepare(files, config, strategy | {"iterations": 601}, 2000)
    with pytest.raises(ValueError, match="1–3600"):
        search.prepare(files, config, strategy | {"seconds": 3601}, 2000)


def test_c_individual_vehicle_regression_blocks_scoring_and_replays(project, evidence):
    files, config, _ = project
    base = gh_c.baseline(files, config)
    candidate = scope.apply(
        files, config, {"policy.py#block:construct": "    return extra + 0.1 * delay\n"}
    )
    staged = {
        name: text
        for name, text in candidate.items()
        if name.endswith(".py") or name == config["development"]
    }
    result = gh_c.measure(staged, config, baseline=base)
    assert result["score"] is None and not result["valid"]
    assert result["searchGuard"]["failures"] == [
        {
            "name": "vehicles",
            "instance": "mock-0",
            "direction": "min",
            "baseline": 1,
            "value": 2,
        }
    ]
    assert gh_c.replay(candidate, config, result, baseline=base) == result
    with pytest.raises(ValueError, match="成绩"):
        gh_c.replay(candidate, config, result | {"valid": True}, baseline=base)
    with pytest.raises(ValueError, match="基线"):
        gh_c.measure(staged, config, baseline=base | {"baselineSource": "official5s"})


@pytest.mark.parametrize(
    ("freeze", "total_distance"),
    [(False, False), (True, False), (True, True)],
    ids=["holdout-sealed", "freeze-and-replay", "distance-freeze-and-replay"],
)
def test_c_real_worker_with_local_cli_and_route_evidence(
    tmp_path, evidence, monkeypatch, freeze, total_distance
):
    cli = tmp_path / "mock-codex"
    cli.write_text(
        f"#!{sys.executable} -S\n"
        + r"""import json, sys
contents = sys.stdin.read()
assert all(text not in contents for text in ("NODE_COORD_SECTION", "test.json", "judge.py", "routes"))
payload = json.loads(contents.splitlines()[-1])
label = payload["id"]
body = {
    "P01": "    return extra + float(delay)\n",
    "P02": "    return extra + 0.1 * delay\n",
    "P03": "    return extra + 0.2 * delay\n",
}[label]
if label == "P03":
    previous = payload["feedback"][-1]
    assert previous["screening"]["status"] == "guard"
    failure = previous["searchGuard"]["failures"][0]
    if payload["direction"] == "min":
        assert failure["case"] == 1 and "instance" not in failure
        assert "mock-0" not in contents
        assert "Minimize the sum" in contents and "meanGainPct" in contents
    else:
        assert failure["instance"] == "mock-0"
    assert payload["parent"] == "P00"
response = {"hypothesis": "本地测试", "changes": {"policy.py#block:construct": body}}
for event in (
    {"type": "thread.started", "thread_id": "local"},
    {"type": "turn.started"},
    {"type": "item.completed", "item": {"type": "agent_message", "text": json.dumps(response)}},
    {"type": "turn.completed", "usage": {"output_tokens": 5}},
):
    print(json.dumps(event))
"""
    )
    cli.chmod(0o700)
    monkeypatch.setattr(
        workspace, "codex", lambda name: CodexAgent(model=name, executable=str(cli))
    )
    load_cases = "_cases_for_development"
    run_evidence = "_run_with_evidence"
    if freeze:

        def frozen_cases(files, cfg, *, test=False):
            if test:
                (folder,) = (tmp_path / "data" / "projects").iterdir()
                assert history.load(folder)["frozen"] == "P03"
            return _cases_for_frozen_winner(files, cfg, test=test)

        monkeypatch.setattr(gh_b, "_cases", frozen_cases)
        monkeypatch.setattr(gh_c, "_run", _run_with_improvement)
        if total_distance:
            monkeypatch.setattr(
                gh_distance.Study,
                "run",
                lambda self, *args: _run_with_improvement(*args),
            )
            monkeypatch.setattr(gh_alns, "check_environment", lambda **kw: None)
        load_cases = "_cases_for_frozen_winner"
        run_evidence = "_run_with_improvement"
    fixture_evaluator = tmp_path / "fixture_evaluator.py"
    fixture_evaluator.write_text(
        f"""
from algo_rsi.projects import gh_b, gh_c, gh_distance
from algo_rsi.projects.worker import evaluate as real_evaluate
from test_gh_c_platform import {load_cases}, {run_evidence}


def evaluate(program_path, *, directory):
    gh_b._cases = {load_cases}
    gh_c._run = {run_evidence}
    gh_distance.Study.run = lambda self, *args: {run_evidence}(*args)
    return real_evaluate(program_path, directory=directory)
"""
    )
    controller_for = search.controller_for

    def controller_with_evidence(
        folder, algorithm, db, client, evaluator, provider, length, *, cascade
    ):
        assert evaluator == worker.__file__ and not cascade
        return controller_for(
            folder,
            algorithm,
            db,
            client,
            str(fixture_evaluator),
            provider,
            length,
            cascade=cascade,
        )

    monkeypatch.setattr(search, "controller_for", controller_with_evidence)
    root = gh_distance.EXAMPLES / gh_distance.C.name if total_distance else gh_c.ROOT
    app = Workspace(tmp_path / "repo", tmp_path / "data", None, roots=(root,))
    meta = app.write("/api/projects/inspect", {"id": "local-1"})
    assert meta["nativeSearch"]["maxCalls"] == 2000
    assert meta["nativeSearch"].get("objective") == (
        "totalDistance" if total_distance else None
    )
    strategy = meta["nativeSearch"]["strategy"] | {"iterations": 1, "seconds": 60}
    plan = app.write(
        "/api/projects/plan",
        {
            "snapshot": meta["snapshot"],
            "config": meta["config"],
            "trusted": True,
            "limit": 5,
            "strategy": strategy,
        },
    )
    consent = {"ticket": plan["ticket"], "confirm": plan["token"], "consent": True}
    with pytest.raises(Problem, match="确认调用上限"):
        app.write("/api/projects/start", consent)
    run = app.write("/api/projects/start", consent | {"confirmLimit": 5})
    app.projects.worker.join(timeout=15)
    assert app.projects.active is None
    folder = app.projects.folder(run["id"])
    record = history.load(folder)
    assert record["status"] == "completed"
    assert record["stopReason"] == "iterations"
    assert [event["verdict"] for event in record["events"]] == [
        "invalid_response",
        "invalid_candidate",
        "promoted" if freeze else "tie",
    ]
    if freeze:
        assert record["selected"] == record["frozen"] == "P03"
        assert record["events"][2]["evaluation"]["score"] > 0
        report = record["testReport"]
        assert report["passed"] and report["candidate"]["score"] > 0
        assert report["baseline"]["artifacts"]["instances"][0]["name"] == "held-0"
        assert report["baseline"]["artifacts"]["instances"][0]["distance"] == 2022
        assert report["candidate"]["artifacts"]["instances"][0]["distance"] == 2020
        if total_distance:
            assert report["baseline"]["score"] == 2022 * 6
            assert report["candidate"]["score"] == 2020 * 6
            assert report["candidate"]["artifacts"]["comparison"]["meanGainPct"] > 0
            assert record["baseline"]["score"] == 2002 * 6
            assert record["events"][2]["evaluation"]["score"] == 2000 * 6
    else:
        assert record["selected"] == "P00" and record["testReport"] is None
        assert record["events"][2]["evaluation"]["score"] == 0

    def no_solve(*args):
        pytest.fail("offline replay called a solver")

    monkeypatch.setattr(gh_c, "_run", no_solve)
    monkeypatch.setattr(gh_distance.Study, "run", no_solve)
    assert app.write("/api/projects/verify", run) == {"verified": True}


def test_c_deadline_before_provider_starts_does_not_spend_request(
    project, evidence, tmp_path, monkeypatch
):
    from algo_rsi.experiment.records import now

    files, config, strategy = project
    strategy = strategy | {"seconds": 60}
    plan = search.prepare(files, config, strategy, 2)
    work = tmp_path / ("2" * 32)
    record = search.begin(work, files, plan, mode="offline")
    clock = [0.0]
    monkeypatch.setattr(search, "monotonic", lambda: clock[0])

    class Engine:
        async def run_evolution(self, *, start_iteration, max_iterations):
            assert start_iteration == max_iterations == 1
            clock[0] = 60

    @contextmanager
    def controller(files, cfg, database, provider, *, native):
        assert native
        yield Engine(), tmp_path, 0

    def admit(event):
        event["at"] = now()
        return True

    monkeypatch.setattr(search, "controller", controller)
    trial = search.Trial(work, files, record, object())
    asyncio.run(trial.run(admit, lambda: None))
    assert record["stopReason"] == "time"
    assert record["elapsed"] == 60 and record["events"] == []
    assert record["selected"] == "P00" and record["testReport"] is None
    assert search.verify(work) == {"verified": True}
