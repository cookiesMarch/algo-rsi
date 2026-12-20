"""Registered GH1000 runs keep their trusted executor when scope is narrowed."""

import json
from pathlib import Path

import pytest
from test_gh_c_platform import _cases

from algo_rsi.experiment.records import digest, save
from algo_rsi.projects import gh_b, gh_e, gh_e_runner, gh_study, history, scope, search
from algo_rsi.server import Problem, Workspace

FUNCTION = "policy.py#function:construct"
MODULE = "policy.py#module"


@pytest.fixture
def project():
    files = scope.directory(gh_e.ROOT)
    return files, scope.manifest(files)


@pytest.mark.parametrize("include_operator", [False, True])
def test_registration_binds_selected_and_locked_code(project, include_operator):
    files, original = project
    targets = [FUNCTION]
    if include_operator:
        targets.append("operators.py#module")
    config = original | {"targets": targets}
    gh_e.require_original(files, config)
    old = scope.preview(files, config)[FUNCTION]
    candidate = scope.apply(files, config, {FUNCTION: old.replace("0.15", "0.1")})
    assert gh_study.registered(candidate, config) is gh_e

    staged = {
        name: source
        for name, source in candidate.items()
        if name.endswith(".py") or name == config["development"]
    }
    assert gh_study.registered(staged, config, development_only=True) is gh_e
    assert gh_study.registered(candidate, config | {"searchGuards": {}}) is None
    assert (
        gh_study.registered(candidate | {"judge.py": files["judge.py"] + "\n"}, config)
        is None
    )
    assert (
        gh_study.registered(
            candidate | {"algorithm.py": files["algorithm.py"] + "\n"}, config
        )
        is None
    )
    assert (
        gh_study.registered(
            candidate
            | {
                "policy.py": candidate["policy.py"].replace(
                    "return after < before", "return True"
                )
            },
            config,
        )
        is None
    )
    with pytest.raises(ValueError, match="超出了授权范围"):
        scope.apply(files, config, {MODULE: candidate["policy.py"]})


def test_marker_options_respect_original_boundaries():
    files = {
        "solver.py": "# EVOLVE-BLOCK-START move\ndef f():\n    return 1\n# EVOLVE-BLOCK-END\n"
    }
    module = "solver.py#module"
    block = "solver.py#block:move"
    function = "solver.py#function:f"
    config = {"evaluator": "judge.py:evaluate", "targets": [module]}
    assert scope.target_options(files, config) == [module, function, block]
    original = config | {"targets": [block]}
    assert scope.target_options(files, original) == [block]
    with pytest.raises(ValueError, match="原授权范围"):
        scope.validate_narrowing(files, config, original)


@pytest.mark.parametrize("duration", [None, 2, 4])
def test_narrow_candidate_keeps_native_evaluation_and_replay(
    project, monkeypatch, duration
):
    files, original = project
    config = original | {"targets": [FUNCTION]}
    if duration:
        config["solverSeconds"] = duration
        scope.validate(files, config)
    changed = scope.preview(files, config)[FUNCTION].replace("0.15", "0.1")
    candidate = scope.apply(files, config, {FUNCTION: changed})
    partitions = []

    def cases(_files, _config, *, test=False):
        partitions.append(test)
        return _cases()

    def solve(case, source, *, vehicle_cap=None, deadline=None, seconds=5):
        assert seconds == (duration or 5)
        routes = [list(range(1, 1001))]
        assert source.keys() == gh_e.MODULES
        if vehicle_cap is None:
            assert source["policy.py"] == files["policy.py"]
            routes[0][1], routes[0][2] = routes[0][2], routes[0][1]
        else:
            assert source["policy.py"] == candidate["policy.py"]
            assert vehicle_cap == 1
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
    monkeypatch.setattr(gh_e_runner, "solve", solve)
    baseline = gh_e.baseline(files, config)
    result = gh_e.measure(candidate, config, baseline=baseline)
    assert result["score"] < baseline["score"]
    assert gh_e.replay(files, config, baseline) == baseline
    assert gh_e.replay(candidate, config, result, baseline=baseline) == result
    assert partitions == [False, False, False, False]

    holdout = gh_e.assess(files, config, candidate)
    assert holdout["passed"]
    assert gh_e.assess(files, config, candidate, saved=holdout) == holdout
    assert partitions[-2:] == [True, True]
    if duration:
        assert baseline["solverSeconds"] == result["solverSeconds"] == duration
        with pytest.raises(ValueError):
            gh_e.replay(files, original | {"targets": [FUNCTION]}, baseline)
        context = gh_e.proposal_context(files, baseline, config)
        assert f"{duration} seconds" in context["protocol"]
        assert "5-second" not in context["interfaces"]["interfaces.py"]
    for invalid in (0, True, 2.5, 6):
        assert not gh_e.matches(files, config | {"solverSeconds": invalid})


def _plan(app, meta, config):
    preset = meta.get("quickstart") or meta["reuse"]
    return app.write(
        "/api/projects/plan",
        {
            "snapshot": meta["snapshot"],
            "config": config,
            "trusted": True,
            "limit": preset["limit"],
            "strategy": preset["strategy"],
            "approvedDependencies": meta["intake"]["environment"]["dependencies"],
        },
    )


def test_import_only_narrows_trusted_regions(tmp_path, monkeypatch):
    project = scope.directory(Path("examples/quickstart/vrptw"))
    app = Workspace(tmp_path / "repo", tmp_path / "data", None)
    try:
        meta = app.write("/api/projects/inspect", {"files": project})
        assert len(meta["config"]["targets"]) == 3
        assert len(meta["allowedTargets"]) == 14
        assert FUNCTION in meta["allowedTargets"]
        assert "solver.py#module" in meta["targets"]
        assert "solver.py#module" not in meta["allowedTargets"]

        def checked(files, config, *args, **kwargs):
            assert config["targets"] == [FUNCTION]
            gh_e.require_original(files, config)
            raise ValueError("已进入登记原版预检")

        monkeypatch.setattr(search, "prepare", checked)
        for targets, message in (
            ([], "请选择"),
            ([MODULE, FUNCTION], "重叠"),
            (["solver.py#module"], "原授权范围"),
        ):
            with pytest.raises(Problem, match=message):
                _plan(app, meta, meta["config"] | {"targets": targets})
        with pytest.raises(Problem, match="登记原版预检"):
            _plan(app, meta, meta["config"] | {"targets": [FUNCTION]})
    finally:
        app.close()


@pytest.mark.parametrize("targets", [[MODULE], [FUNCTION]])
def test_reuse_cannot_widen_frozen_scope(project, tmp_path, monkeypatch, targets):
    files, original = project
    app = Workspace(tmp_path / "repo", tmp_path / "data", None)
    try:
        key = "a" * 32
        folder = app.projects.root / key
        folder.mkdir(parents=True)
        config = original | {"targets": targets}
        p00 = {"sources": history.changed(files, config)}
        settings = json.loads(files["strategy.json"])
        record = {
            "id": key,
            "snapshot": digest(files),
            "initial": digest(p00),
            "config": config,
            "study": gh_e.SPEC,
            "limit": settings["limit"],
            "strategy": settings["strategy"],
        }
        save(folder / "snapshot.json", files)
        save(folder / "P00.json", p00)
        history.store(folder, record)

        meta = app.write("/api/projects/inspect", {"reuse": key})
        assert meta["config"]["targets"] == targets
        assert FUNCTION in meta["allowedTargets"]
        assert (MODULE in meta["allowedTargets"]) == (targets == [MODULE])
        assert "operators.py#module" not in meta["allowedTargets"]

        def checked(files, config, *args, **kwargs):
            assert config["targets"] == [FUNCTION]
            gh_e.require_original(files, config)
            raise ValueError("已进入登记原版预检")

        monkeypatch.setattr(search, "prepare", checked)
        with pytest.raises(Problem, match="原授权范围"):
            _plan(app, meta, config | {"targets": ["operators.py#module"]})
        if targets == [FUNCTION]:
            with pytest.raises(Problem, match="原授权范围"):
                _plan(app, meta, config | {"targets": [MODULE]})
        with pytest.raises(Problem, match="登记原版预检"):
            _plan(app, meta, config | {"targets": [FUNCTION]})
        assert history.load(folder) == record
    finally:
        app.close()


@pytest.mark.parametrize("seconds", [None, 2, 4, 5])
def test_downloaded_narrow_original_remains_registered(project, tmp_path, seconds):
    files, original = project
    cfg = original | {"targets": [FUNCTION], "title": "窄选区"}
    if seconds:
        cfg["solverSeconds"] = seconds
    download = history.delivery_files(files, cfg)
    app = Workspace(tmp_path / "repo", tmp_path / "data", None)
    try:
        meta = app.write("/api/projects/inspect", {"files": download})
        assert meta["config"] == cfg
        assert meta["allowedTargets"] == [FUNCTION]
        assert meta["nativeSearch"]["developmentCount"] == 6
        assert meta["fixedSeconds"] == 5
        gh_e.require_original(app.projects.snapshot[1], cfg)
        with pytest.raises(Problem):
            app.write(
                "/api/projects/inspect",
                {"files": history.delivery_files(files, cfg | {"guards": {}})},
            )
    finally:
        app.close()


def test_restricted_rewrite_preserves_callers(project):
    from algo_rsi.projects import worker

    files, original = project
    cfg = original | {"targets": [FUNCTION, "algorithm.py#module"]}
    before = scope.preview(files, cfg)
    key = "algorithm.py#module"
    changed = before[key] + "\n# restricted change\n"

    def decode(changes):
        return worker.decode(
            json.dumps({"hypothesis": "修改", "changes": changes}),
            files,
            cfg,
            [],
            native=True,
            full=True,
            replacements_only=True,
        )

    assert decode({key: changed})["changes"] == {key: changed}
    body = before[FUNCTION].replace("slack):", "slack, other=0):")
    assert not gh_e.matches(scope.apply(files, cfg, {FUNCTION: body}), cfg)
    for bad in ({FUNCTION: body}, {MODULE: files["policy.py"]}):
        with pytest.raises(worker.RuleError):
            decode(bad)
