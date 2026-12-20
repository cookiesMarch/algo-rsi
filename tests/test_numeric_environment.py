"""Real offline numeric wheels, task registration and admission limits."""

import json
import os
import sys
from pathlib import Path

import pytest

from algo_rsi.custom.strategy import PRESETS
from algo_rsi.projects import environment, intake, runner, scope, search, task, worker
from algo_rsi.server import Problem, Workspace

PROJECT = Path(__file__).resolve().parents[1] / "examples/projects/circle"
APPROVED = ["numpy==2.5.5", "scipy==1.18.1"]

mac = pytest.mark.skipif(
    sys.platform != "darwin" or os.uname().machine != "arm64",
    reason="approved numeric wheels require macOS arm64",
)


def test_time_registration_is_not_selected_by_title_dependency_or_flag():
    files = scope.directory(PROJECT)
    assert environment.fixed_seconds(files) == 200
    old = {k: v for k, v in files.items() if k not in {"pyproject.toml", "uv.lock"}}
    assert environment.fixed_seconds(old) is None
    assert scope.solve_limit(intake.inspect(old)["config"]) == 3
    for path in ("solver.py", "optim.py", "judge.py", "dev.json"):
        assert environment.fixed_seconds(files | {path: files[path] + "\n"}) is None
    with pytest.raises(ValueError, match="1–3"):
        scope.solve_limit({"solverSeconds": 200})
    assert environment.describe(
        {"pyproject.toml": '[project]\ndependencies = ["scipy==1.18.0"]'}
    )["error"]


@mac
def test_import_consent_baseline_and_remaining_time(tmp_path):
    app = Workspace(tmp_path / "repo", tmp_path / "data", None)
    files = scope.directory(PROJECT)
    meta = app.write("/api/projects/inspect", {"files": files})
    assert meta["fixedSeconds"] == 200
    body = {
        "snapshot": meta["snapshot"],
        "trusted": True,
        "config": meta["config"],
        "strategy": PRESETS["quick"] | {"seconds": 600},
        "limit": 2,
    }
    with pytest.raises(Problem, match="确认项目依赖"):
        app.write("/api/projects/plan", body)
    with pytest.raises(Problem):
        app.write(
            "/api/projects/plan",
            body
            | {
                "approvedDependencies": APPROVED,
                "config": meta["config"] | {"environment": {"solverSeconds": 200}},
            },
        )
    plan = app.write("/api/projects/plan", body | {"approvedDependencies": APPROVED})
    cfg = plan["config"]
    env = cfg["environment"]
    assert env["solverSeconds"] == 200 and env["threads"] == 1
    assert plan["baseline"]["metrics"]["radiusSum"] == pytest.approx(1.5766655250450543)
    for metric in ("bks", "signedGapPct"):
        with pytest.raises(ValueError, match="本地参考指标"):
            task.score(files, cfg | {"searchGuards": {metric: "min"}})
    prompt = worker.prompt(cfg, scope.preview(files, cfg), {})
    assert "scipy==1.18.1" in prompt and "200 wall seconds" in prompt
    trial = search.Trial(tmp_path, files, body | plan, None)
    assert trial.reason(0, 280) is None
    assert trial.reason(0, 291) == "insufficient_time"
    for changed in (
        {"entry": "optim.py:dot"},
        {"solverSeconds": 1},
        {"targets": ["optim.py#module"]},
    ):
        with pytest.raises(ValueError, match="登记任务"):
            task.score(files, cfg | changed)


@mac
def test_sandbox_native_wheels_and_minimize_run_without_extra_privileges(tmp_path):
    files = scope.directory(PROJECT)
    signature = environment.prepare(files)
    cfg = intake.inspect(files)["config"] | {"environment": signature}
    staged = {k: v for k, v in files.items() if k.endswith(".py") or k == "dev.json"}
    with environment.activate(files, signature) as site:
        source = """
import os, resource, subprocess
from pathlib import Path
import numpy as np
from scipy.optimize import minimize
assert all(os.environ[k]=="1" for k in ("OMP_NUM_THREADS","OPENBLAS_NUM_THREADS","VECLIB_MAXIMUM_THREADS"))
assert resource.getrlimit(resource.RLIMIT_CPU) == (200,200)
assert not os.uname().nodename
assert not __import__("importlib.util").util.find_spec("openevolve")
for operation in (
    lambda: Path(np.__file__).open("a"),
    lambda: Path("../judge/judge.py").read_text(),
    lambda: Path("/etc/hosts").read_text(),
    lambda: subprocess.run(["/usr/bin/true"]),
    lambda: __import__("socket").socket().bind(("127.0.0.1",0)),
):
    try:
        operation()
    except OSError:
        continue
    raise AssertionError
x = minimize(lambda x: np.dot(x,x), [4.,-3.]).x
assert np.linalg.norm(x) < 1e-5
""" + staged["solver.py"]
        # Use the same staging and worker interface as a live evaluation.
        # No provider, search, or recorded experiment is involved.
        changes = {"solver.py#module": source}
        grant = {
            "id": "P01",
            "dependencySite": str(site),
            "config": cfg,
            "parentSources": {},
        }
        (tmp_path / "grant.json").write_text(json.dumps(grant))
        (tmp_path / "development.json").write_text(json.dumps(staged))
        (tmp_path / "program").write_text(worker.pack(changes))
        turn = tmp_path / "P01"
        turn.mkdir()
        (turn / "receipt.json").write_text(
            json.dumps({"response": {"changes": changes}})
        )
        worker.evaluate(str(tmp_path / "program"), directory=str(tmp_path))
        result = json.loads((turn / "evaluation.json").read_text())
        assert result["valid"] and result["metrics"]["radiusSum"] == pytest.approx(
            1.5766655250450543
        )
        with pytest.raises(ValueError, match="单线程"):
            task.score(
                staged,
                cfg,
                staged
                | {
                    "solver.py": """
import threading, time
def solve(payload):
    t = threading.Thread(target=time.sleep, args=(0.2,))
    t.start()
    t.join()
    return []
"""
                },
                site=site,
            )
        with pytest.raises(ValueError, match="不匹配"):
            task.score(staged, cfg, staged | {"optim.py": "pass"}, site=site)
        with pytest.raises(ValueError, match="不匹配"):
            runner.evaluate(
                staged | {"judge.py": "pass"},
                cfg["entry"],
                cfg["evaluator"],
                "dev.json",
                "max",
                solver_seconds=200,
                dependency_site=site,
            )


@mac
def test_ordinary_numeric_project_does_not_inherit_long_task():
    files = {
        "pyproject.toml": (PROJECT / "pyproject.toml").read_text(),
        "solver.py": """
def solve(data):
    import resource
    import numpy as np
    assert resource.getrlimit(resource.RLIMIT_CPU) == (2,2)
    return np.dot(data,data).item()
""",
        "judge.py": """
def evaluate(run,data):
    return dict(valid=True, score=run(data), direction="min", metrics={}, feedback="")
""",
        "dev.json": "[2,3]",
    }
    signature = environment.prepare(files)
    cfg = intake.inspect(files)["config"] | {"environment": signature}
    assert "solverSeconds" not in signature
    assert task.score(files, cfg)["score"] == 13
    with pytest.raises(ValueError, match="登记任务"):
        task.score(files, cfg | {"environment": signature | {"solverSeconds": 200}})


@mac
@pytest.mark.parametrize("duration", [200, 7, 2])
def test_long_solver_and_judge_have_distinct_deadlines(monkeypatch, duration):
    files = scope.directory(PROJECT)
    cfg = intake.inspect(files)["config"] | {"environment": environment.prepare(files)}
    if duration != 200:
        cfg["solverSeconds"] = cfg["environment"]["solverSeconds"] = duration
    assert environment.turn_seconds(cfg) == 110 + duration
    times = {}

    def clock(directory, target, value, deadline, **kwargs):
        times[directory.name] = deadline - runner.time.monotonic()
        if kwargs.get("kind"):
            assert kwargs["run"]({}) == 1
            return {
                "valid": True,
                "score": 1,
                "direction": "max",
                "metrics": {},
                "feedback": "",
            }
        assert kwargs["cpu_seconds"] == duration
        return 1

    monkeypatch.setattr(runner, "_execute", clock)
    task.score(files, cfg)
    assert times["solver"] == pytest.approx(duration, abs=0.1)
    assert times["judge"] == pytest.approx(duration + 15, abs=0.1)


@mac
@pytest.mark.parametrize("width", [1, 2])
def test_numeric_proposal_wire_keeps_reference_metrics_and_layouts_local(
    tmp_path, monkeypatch, width
):
    """Exercise OpenEvolve and the actual CLI transport using a local reply fixture."""
    from algo_rsi.agent import CodexAgent
    from algo_rsi.projects import history, workspace

    files = scope.directory(PROJECT)
    if width == 1:
        monkeypatch.setenv("ALGO_RSI_CANDIDATE_WORKERS", "1")
    else:
        monkeypatch.delenv("ALGO_RSI_CANDIDATE_WORKERS", raising=False)
        (tmp_path / "overlap").touch()
    from openevolve.process_parallel import ProcessParallelController

    callbacks = []
    start = ProcessParallelController.start

    def capture(pool):
        callbacks.append(pool.config.evaluator.timeout)
        start(pool)

    monkeypatch.setattr(ProcessParallelController, "start", capture)
    count = 3 if width == 1 else 6
    (tmp_path / "source").write_text(files["solver.py"])
    cli = tmp_path / "reply"
    cli.write_text(
        f"#!{sys.executable} -S\n"
        + r"""
import json,pathlib,sys
root=pathlib.Path(__file__).parent
text=sys.stdin.read()
label=json.loads(text.splitlines()[-1])["id"]
(root/label).write_text(text)
source=(root/"source").read_text().replace("Random(42)",f"Random({int(label[1:])})")
if label in {"P01","P02"} and (root/"overlap").exists():
    source = "import time\ntime.sleep(0.8)\n" + source
response={"hypothesis":"离线协议测试","changes":{"solver.py#module":source}}
context=json.loads(text.splitlines()[-1])["researchContext"]
response["research"]=dict(observation="基线可行" if not context["memories"] else "前轮已评测",mechanism="更换采样",expected="改善得分")
for e in [{"type":"thread.started","thread_id":"local"},
          {"type":"turn.started","model":sys.argv[sys.argv.index("--model")+1]},
          {"type":"item.completed","item":{"type":"agent_message","text":json.dumps(response)}},
          {"type":"turn.completed","usage":{"output_tokens":5}}]:
    print(json.dumps(e))
"""
    )
    cli.chmod(0o700)
    monkeypatch.setattr(
        workspace, "codex", lambda name: CodexAgent(model=name, executable=str(cli))
    )
    app = Workspace(tmp_path / "repo", tmp_path / "data", None)
    meta = app.write("/api/projects/inspect", {"files": files})
    plan = app.write(
        "/api/projects/plan",
        {
            "snapshot": meta["snapshot"],
            "trusted": True,
            "config": meta["config"],
            "strategy": PRESETS["quick"]
            | {
                "qualitySearch": True,
                "searchMode": "adaptive",
                "iterations": count,
                # Enough for independent solves, less than two sequential turns.
                "seconds": 500,
                "target": 2.635983084919,
            },
            "limit": count,
            "approvedDependencies": APPROVED,
        },
    )
    run = app.write(
        "/api/projects/start",
        {
            "ticket": plan["ticket"],
            "confirm": plan["token"],
            "consent": True,
            **({"confirmLimit": count} if count > 4 else {}),
        },
    )
    app.projects.worker.join(timeout=30)
    path = app.projects.folder(run["id"])
    record = history.load(path)
    assert record["status"] == "completed" and len(record["events"]) == count
    assert (
        record["candidateWorkers"]
        == plan["solveSlots"]
        == record["solveSlots"]
        == width
    )
    if width == 2:
        first, second = (event["execution"] for event in record["events"][:2])
        overlap = min(first["solveEnd"], second["solveEnd"]) - max(
            first["solveStart"], second["solveStart"]
        )
        assert overlap > 0, (first, second)
    monkeypatch.setenv("ALGO_RSI_CANDIDATE_WORKERS", str(3 - width))
    assert callbacks == [width * environment.TURN_SECONDS]
    assert (
        callbacks[0] > width * 200
        and record["config"]["environment"]["solverSeconds"] == 200
    )
    assert plan["promptPreview"] == (tmp_path / "P01").read_text()
    results = {"P00": record["baseline"]}
    seen_refs = set()
    costs_seen = set()
    assert record["exchangePolicy"] == 1
    for event in record["events"]:
        label = event["id"]
        assert event["selectionEvidence"]["policy"] == "openevolve-0.4.1-continuous"
        text = (tmp_path / label).read_text()
        receipt = history.select(path, record, label)["receipt"]
        assert receipt["prompt"] == text
        assert receipt["execution"] == event["execution"]
        for marker in (
            "2.63598",
            "packomania",
            "bks",
            "gap",
            "差距",
            "judge.py",
            "def evaluate",
            "rsi-checks",

            "geometry.relax",
            "alphaevolve",
        ):
            assert marker not in text.lower()
        request = json.loads(text.splitlines()[-1])
        assert request["direction"] == "max" and "最大化" in request["goal"]
        policy = request["qualitySearch"]
        if policy["explorationType"] == "independent":
            assert "parentScore" not in request and "references" not in policy
            assert policy["baselineScore"] == results["P00"]["metrics"]["radiusSum"]
            assert request["researchContext"]["memories"] == []
        else:
            assert (
                request["parentScore"]
                == results[event["parent"]]["metrics"]["radiusSum"]
            )
        # A real duration can also equal the sentinel from the layout fixture.
        # Account only for timestamps checked against the trusted host below.
        timed_occurrences = 0
        for row in request["researchContext"]["memories"]:
            actual = next(e for e in record["events"] if e["id"] == row["id"])
            assert actual["commitOrder"] <= event["dispatchedAfter"]
            host = actual["execution"]
            observation = row["observation"]
            assert observation["hostSeconds"] == {
                "model": round(host["modelEnd"] - host["modelStart"], 4),
                "queue": round(host["slotStart"] - host["waitStart"], 4),
                "solve": round(host["solveEnd"] - host["solveStart"], 4),
            }
            assert (
                observation["astFrequencyBuckets"]
                == actual["mechanismSignals"]["structureProfile"]
            )
            timed_occurrences += json.dumps(observation["hostSeconds"]).count("0.0625")
            costs_seen.add(row["id"])
        assert text.count("0.0625") == timed_occurrences
        for ref in policy.get("references", []):
            seen_refs.add(ref["id"])
            assert ref["score"] == results[ref["id"]]["metrics"]["radiusSum"]
        for old in results.values():
            assert str(old["metrics"]["signedGapPct"]) not in text
            assert str(old["artifacts"]["circles"][0][0]) not in text
        results[label] = event["evaluation"]
    assert seen_refs and costs_seen
    assert record["researchPolicy"] == 1
    first = record["events"][0]
    assert first["research"]["claim"]["mechanism"] == "更换采样"
    assert first["research"]["observation"]["score"] == first["evaluation"]["score"]
    assert any(
        e["research"]["claim"]["observation"] == "前轮已评测" for e in record["events"]
    )
    assert app.write("/api/projects/verify", run) == {"verified": True}

    def no_solver(*args, **kwargs):
        pytest.fail("Saved output review must not run any solver")

    monkeypatch.setattr(task, "score", no_solver)
    monkeypatch.setattr(task, "measure", no_solver)
    assert app.write("/api/projects/verify", run | {"scope": "savedOutputs"}) == {
        "scope": "savedOutputs",
        "verified": True,
        "missingInvalidOutputs": [],
    }
    if width == 2:
        history.store(path, record | {"solveSlots": 1})
        with pytest.raises(Problem, match="复算未通过"):
            app.write("/api/projects/verify", run | {"scope": "savedOutputs"})
    first["execution"]["solveStart"] += 1
    history.store(path, record)
    with pytest.raises(Problem, match="复算未通过"):
        app.write("/api/projects/verify", run | {"scope": "savedOutputs"})
    first["execution"] = history.select(path, record, "P01")["receipt"]["execution"]
    first["research"]["claim"]["mechanism"] = "篡改"
    history.store(path, record)
    with pytest.raises(Problem, match="复算未通过"):
        app.write("/api/projects/verify", run | {"scope": "savedOutputs"})
    first["research"]["claim"]["mechanism"] = "更换采样"
    record["baseline"]["artifacts"]["circles"][0][2] = 1.0
    history.store(path, record)
    with pytest.raises(Problem, match="复算未通过"):
        app.write("/api/projects/verify", run | {"scope": "savedOutputs"})


def test_registered_reference_prefers_distinct_exact_outputs_over_equal_score():
    from algo_rsi.custom.islands import Search

    files = scope.directory(PROJECT)
    config = intake.inspect(files)["config"]
    assert environment.sampling_profile(files, config) is None
    profile = environment.sampling_profile(
        files,
        config
        | {
            "environment": {
                "protocol": "uv-numeric-v1",
                "dependencies": APPROVED,
                "threads": 1,
                "solverSeconds": 200,
            }
        },
    )
    db = Search(
        PRESETS["quick"] | {"qualitySearch": True, "searchMode": "adaptive"},
        "def solve(data): return 0",
        1,
        "max",
    )
    sampler = db.adaptive
    sampler.result_key = profile.result_key
    sampler.local_metrics = profile.local_metrics

    def result(rows):
        return {
            "valid": True,
            "score": 1,
            "metrics": {"bks": 4, "signedGapPct": 75, "work": 5},
            "artifacts": {"circles": rows},
        }

    baseline = result([[1], [2]])
    events = []
    for i, rows in enumerate(
        ([[2], [1]], [[3], [4]], [[4], [3]], [[5], [6]], [[7], [8]]), 1
    ):
        db.observe_history(baseline, events, i)
        db.select(i)
        db.apply(i, f"def solve(data): return {i}", result(rows))
        events.append({"id": f"P{i:02d}", "evaluation": result(rows)})
    db.observe_history(baseline, events, 6)
    assert sampler.metric_keys == ("work",)
    assert sampler.metrics["P01"] == {"work": 5}
    parent = db.programs["P00"]
    refs = [("global", db.programs[f"P{i:02d}"]) for i in range(1, 5)]
    # P01 duplicates the parent; P03 duplicates P02. P05 is still in the
    # population. One slot remains for a different mechanism with the same output.
    selected = sampler._distinct_references(db, parent, refs)[:4]
    assert [p.id for _, p in selected] == ["P02", "P04", "P05", "P01"]
    assert profile.result_key(result([[1], [2.000000000000001]])) != profile.result_key(
        baseline
    )


@mac
def test_numpy_only_profile_does_not_expose_a_bundled_optimizer():
    files = scope.directory(PROJECT)
    original = dict(files)
    del files["optim.py"]
    files["pyproject.toml"] = '[project]\ndependencies = ["numpy==2.5.5"]'
    assert environment.fixed_seconds(files) == 200
    assert environment.fixed_seconds(files | {"optim.py": original["optim.py"]}) is None
    assert (
        environment.fixed_seconds(files | {"judge.py": files["judge.py"] + "\n"})
        is None
    )
    assert (
        environment.fixed_seconds(
            files | {"pyproject.toml": original["pyproject.toml"]}
        )
        is None
    )
    signature = environment.prepare(files)
    assert signature["dependencies"] == ["numpy==2.5.5"]
    cfg = intake.inspect(files)["config"] | {"environment": signature}
    with pytest.raises(ValueError, match="登记任务"):
        environment.authorize(
            files, cfg | {"environment": signature | {"dependencies": APPROVED}}
        )
    with (
        environment.activate(original, environment.prepare(original)) as wrong_site,
        pytest.raises(ValueError, match="登记的任务"),
    ):
        task.score(files, cfg, site=wrong_site)
    probe = """
import numpy as np
import resource
assert resource.getrlimit(resource.RLIMIT_CPU) == (200, 200)
for package in ("scipy", "pyscipopt", "optim"):
    try:
        __import__(package)
    except ModuleNotFoundError as error:
        assert error.name == package
    else:
        raise ValueError("unexpected optimizer")
"""
    with environment.activate(files, signature) as site:
        result = task.score(
            files, cfg, files | {"solver.py": probe + files["solver.py"]}, site=site
        )
        assert result["valid"] and result["score"] == 1.5766655250450543


def test_solver_slots_require_registration_and_do_not_rewrite_old_plans(monkeypatch):
    from algo_rsi.experiment.records import digest

    monkeypatch.delenv("ALGO_RSI_CANDIDATE_WORKERS", raising=False)
    files = scope.directory(PROJECT)
    strategy = PRESETS["quick"] | {"qualitySearch": True, "searchMode": "native"}
    env = {"protocol": "uv-numeric-v1", "dependencies": APPROVED, "threads": 1}
    cfg = intake.inspect(files)["config"] | {"environment": env}
    baseline = {
        "valid": True,
        "score": 1,
        "metrics": {},
        "feedback": "",
        "artifacts": {},
    }
    monkeypatch.setattr(task, "score", lambda *args: baseline)
    standard = search.prepare(files, cfg, strategy, 2)
    assert standard["candidateWorkers"] == 1 and "solveSlots" not in standard
    trusted = cfg | {"environment": env | {"solverSeconds": 200}}
    assert search.prepare(files, trusted, strategy, 1)["solveSlots"] == 1
    with pytest.raises(ValueError, match="登记任务"):
        search.prepare(
            files | {"dev.json": files["dev.json"] + " "}, trusted, strategy, 2
        )
    active = search.prepare(files, trusted, strategy, 2)
    assert active.pop("solveSlots") == 2
    legacy = {k: v for k, v in active.items() if k not in {"preview", "token"}}
    replay = search.prepare(files, trusted, strategy, 2, replay_record=legacy)
    assert "solveSlots" not in replay
    assert replay["candidateWorkers"] == 2 and replay["token"] == digest(legacy)


@mac
def test_numeric_scope_can_narrow_without_changing_execution(tmp_path):
    app = Workspace(tmp_path / "repo", tmp_path / "data", None)
    files = scope.directory(PROJECT.parents[1] / "quickstart/circle-packing")
    meta = app.write("/api/projects/inspect", {"files": files})
    module, function = "solver.py#module", "solver.py#function:solve"
    assert set(meta["allowedTargets"]) == {module, function}
    assert meta["config"]["targets"] == [module]

    def plan(targets):
        return app.write(
            "/api/projects/plan",
            {
                "snapshot": meta["snapshot"],
                "trusted": True,
                "approvedDependencies": ["numpy==2.5.5"],
                "config": meta["config"] | {"targets": targets},
                "strategy": PRESETS["quick"] | {"seconds": 600},
                "limit": 2,
            },
        )

    for invalid in ([], ["judge.py#module"], [module, function]):
        with pytest.raises(Problem):
            plan(invalid)
    result = plan([function])
    assert result["config"]["targets"] == [function]
    assert result["config"]["environment"]["solverSeconds"] == 200
    assert result["baseline"]["metrics"]["radiusSum"] == pytest.approx(1.5766655250450543)
    assert set(scope.preview(files, result["config"])) == {function}
    manifest = json.loads(files["rsi.json"]) | {"targets": [function]}
    files["rsi.json"] = json.dumps(manifest)
    meta = app.write("/api/projects/inspect", {"files": files})
    assert meta["allowedTargets"] == [function]
    with pytest.raises(Problem, match="原授权范围"):
        plan([module])
