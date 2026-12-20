"""Offline integration of ALNS V2 registration, evaluation, and audit."""

import json
from io import BytesIO
from zipfile import ZipFile

import pytest
from test_gh_c_platform import _cases

from algo_rsi.experiment.records import digest
from algo_rsi.projects import (
    gh_b,
    gh_e,
    gh_e_runner,
    gh_study,
    history,
    scope,
    search,
    worker,
    workspace,
)
from algo_rsi.server import Workspace


@pytest.fixture
def project():
    files = scope.directory(gh_e.ROOT)
    return files, scope.manifest(files), json.loads(files["strategy.json"])["strategy"]


def test_exact_registration(project):
    files, config, _ = project
    assert gh_study.registered(files, config) is gh_e
    staged = {
        name: text
        for name, text in files.items()
        if name.endswith(".py") or name == config["development"]
    }
    assert gh_study.registered(staged, config, development_only=True) is gh_e
    assert gh_study.registered(staged, config) is None
    for name in files.keys() - gh_e.MODULES:
        assert gh_study.registered(files | {name: files[name] + "\n"}, config) is None
    assert gh_study.registered(files, config | {"searchGuards": {}}) is None
    assert (
        gh_study.registered(staged | {"extra.py": ""}, config, development_only=True)
        is None
    )
    changed = files | {"policy.py": "# permitted"}
    assert gh_study.registered(changed, config) is gh_e
    with pytest.raises(ValueError, match="登记原版"):
        gh_e.require_original(changed, config)


def test_exact_multi_module_edits(project):
    files, config, _ = project
    source = "def a():\n    return 1\n\ndef b():\n    return 2\n"
    files |= {"policy.py": source, "operators.py": "def c():\n    return 3\n"}
    edits = [
        {"region": "policy.py#module", "before": "return 1", "after": "return 8"},
        {"region": "policy.py#module", "before": "return 2", "after": "return 9"},
        {"region": "operators.py#module", "before": "return 3", "after": "return 10"},
    ]
    reply = {"hypothesis": "验证多模块修改", "edits": edits}
    result = worker.decode(json.dumps(reply), files, config, [], full=True, native=True)
    assert result == {
        "hypothesis": reply["hypothesis"],
        "changes": {
            "policy.py#module": source.replace("return 1", "return 8").replace(
                "return 2", "return 9"
            ),
            "operators.py#module": "def c():\n    return 10\n",
        },
    }
    assert worker.decode(json.dumps(result), files, config, [], full=True) == result
    with pytest.raises(ValueError, match="invalid_response"):
        worker.decode(json.dumps(reply), files, config, [])
    for edit in (
        edits[0],
        edits[0] | {"before": "return"},
        edits[0] | {"region": "judge.py#module"},
        edits[0] | {"after": "return 5\nimport os"},
    ):
        with pytest.raises(ValueError, match="invalid_response"):
            worker.decode(
                json.dumps(reply | {"edits": [*edits, edit]}),
                files,
                config,
                [],
                full=True,
            )


def test_plan_and_audit_keep_route_evidence(project, monkeypatch, tmp_path):
    files, config, strategy = project

    def cases(_files, _config, *, test=False):
        assert not test
        return _cases()

    def solve(case, source, *, vehicle_cap=None, deadline=None):
        assert source.keys() == gh_e.MODULES
        routes = [list(range(1, 1001))]
        if vehicle_cap is None:
            routes[0][1], routes[0][2] = routes[0][2], routes[0][1]
        else:
            assert vehicle_cap == 1
            assert deadline == 1234
            if case["name"] == "mock-0":
                routes = [list(range(1, 501)), list(range(501, 1001))]
        return gh_e_runner._select(
            case,
            gh_e._judge().parse(case),
            [(10, routes)],
            {"iterations": 7},
            500,
            None,
            vehicle_cap,
        )

    monkeypatch.setattr(gh_b, "_cases", cases)
    monkeypatch.setattr(gh_e_runner, "check_environment", lambda: None)
    monkeypatch.setattr(gh_e_runner, "solve", solve)
    plan = search.prepare(files, config, strategy, 60)
    baseline = plan["baseline"]
    assert baseline["baselineSource"] == "alns-v2"
    assert baseline["score"] == 2002 * 6
    assert plan["study"]["algorithmMode"] == "full"
    assert set(plan["preview"]) == set(config["targets"])
    assert plan["proposalContext"]["interfaces"] == {
        "interfaces.py": files["interfaces.py"]
    }
    raw_baseline = digest(baseline)
    shown = workspace._client_full_eval(baseline)
    assert digest(baseline) == raw_baseline
    assert all("evidence" in row for row in baseline["artifacts"]["instances"])
    assert all(
        "evidence" not in row and row["routes"]
        for row in shown["artifacts"]["instances"]
    )

    candidate = files | {"policy.py": files["policy.py"] + "\nvalue = 2\n"}
    result = gh_e.measure(candidate, config, baseline=baseline, deadline=1234)
    assert not result["valid"] and result["score"] is None
    assert result["searchGuard"]["failures"][0]["instance"] == "mock-0"

    turn = tmp_path / "turn"
    turn.mkdir()
    (turn / "P01").mkdir()
    grant = {
        "id": "P01",
        "parentSources": {},
        "config": config,
        "nativeKind": "alns",
        "nativeFull": True,
        "nativeDeadline": 1234,
        "developmentBaseline": baseline,
    }
    staged = {
        name: source
        for name, source in files.items()
        if name.endswith(".py") or name == config["development"]
    }
    changes = {"policy.py#module": candidate["policy.py"]}
    (turn / "grant.json").write_text(json.dumps(grant))
    (turn / "development.json").write_text(json.dumps(staged))
    (turn / "P01" / "receipt.json").write_text(
        json.dumps({"response": {"changes": changes}})
    )
    program = turn / "candidate"
    program.write_text(worker.pack(scope.preview(candidate, config)))

    def no_baseline_replay(*args, **kwargs):
        pytest.fail("private worker replayed the frozen baseline")

    with monkeypatch.context() as patch:
        patch.setattr(gh_e, "_replay_baseline", no_baseline_replay)
        assert worker.evaluate(str(program), directory=str(turn)) == {"combined_score": 0}
    measured = json.loads((turn / "P01" / "evaluation.json").read_text())
    assert gh_e.replay(candidate, config, measured, baseline=baseline) == measured

    # The product route starts a real local experiment journal. Its target is
    # already met by the synthetic baseline, so no model request is made.
    monkeypatch.setattr(workspace, "codex", lambda _name: object())
    app = Workspace(tmp_path / "repo", tmp_path / "data", None, roots=(gh_e.ROOT,))
    meta = app.write("/api/projects/inspect", {"id": "local-1"})
    assert meta["fixedSeconds"] == 5
    assert meta["nativeSearch"]["algorithmMode"] == "full"
    approved = app.write(
        "/api/projects/plan",
        {
            "snapshot": meta["snapshot"],
            "config": meta["config"],
            "trusted": True,
            "limit": 2,
            "strategy": strategy | {"target": baseline["score"]},
        },
    )
    started = app.write(
        "/api/projects/start",
        {
            "ticket": approved["ticket"],
            "confirm": approved["token"],
            "consent": True,
        },
    )
    app.projects.worker.join(timeout=10)
    query = {"id": [started["id"]]}
    payload = app.projects.read("run", query)
    assert payload["stopReason"] == "target" and not payload["events"]
    assert all(
        "evidence" not in row for row in payload["baseline"]["artifacts"]["instances"]
    )
    folder = app.projects.folder(started["id"])
    assert all(
        "evidence" in row
        for row in history.load(folder)["baseline"]["artifacts"]["instances"]
    )
    downloaded = app.projects.read("download", query | {"pick": ["P00"]})
    with ZipFile(BytesIO(downloaded)) as bundle:
        assert {name: bundle.read(name).decode() for name in bundle.namelist()} == files

    def no_solve(*args, **kwargs):
        pytest.fail("offline audit called the solver")

    monkeypatch.setattr(gh_e_runner, "solve", no_solve)
    assert search.prepare(files, config, strategy, 60, replay_record=plan) == plan
    assert gh_e.replay(candidate, config, result, baseline=baseline) == result
    with pytest.raises(ValueError, match="记录与路线复核不符"):
        gh_e.replay(candidate, config, result | {"valid": True}, baseline=baseline)
    assert history.delivery_files(candidate, config) == candidate
    assert app.write("/api/projects/verify", started) == {"verified": True}


def test_paired_assessment_replays_synthetic_holdout(project, monkeypatch):
    files, config, _ = project
    winner = files | {"policy.py": files["policy.py"] + "\nvalue = 2\n"}

    def cases(_files, _config, *, test=False):
        assert test
        return _cases()

    def solve(case, source, *, vehicle_cap=None, deadline=None):
        routes = [list(range(1, 1001))]
        if vehicle_cap is None:
            assert source["policy.py"] == files["policy.py"]
            routes[0][1], routes[0][2] = routes[0][2], routes[0][1]
        else:
            assert source["policy.py"] == winner["policy.py"]
            assert vehicle_cap == 1
        return gh_e_runner._select(
            case, gh_e._judge().parse(case), [(10, routes)], {}, 500, None, vehicle_cap
        )

    monkeypatch.setattr(gh_b, "_cases", cases)
    monkeypatch.setattr(gh_e_runner, "solve", solve)
    result = gh_e.assess(files, config, winner)
    assert result["passed"]
    assert result["baseline"]["score"] == 2002 * 6
    assert result["candidate"]["score"] == 2000 * 6

    def no_solve(*args, **kwargs):
        pytest.fail("offline holdout replay called the solver")

    monkeypatch.setattr(gh_e_runner, "solve", no_solve)
    assert gh_e.assess(files, config, winner, saved=result) == result
    with pytest.raises(ValueError, match="独立复评回执不符"):
        gh_e.assess(files, config, winner, saved=result | {"passed": False})
