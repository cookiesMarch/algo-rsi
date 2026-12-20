"""All proposal calls in these tests use a local subprocess double."""

import asyncio
import io
import json
import sys
import zipfile
from hashlib import sha256
from threading import Event

import pytest

from algo_rsi.agent import CodexAgent, routing
from algo_rsi.custom.strategy import PRESETS
from algo_rsi.experiment.records import digest, save
from algo_rsi.projects import (
    batch,
    gh_distance,
    history,
    quality,
    scope,
    search,
    worker,
    workspace,
)
from algo_rsi.server import Problem, Workspace

pytestmark = pytest.mark.skipif(
    sys.platform != "darwin", reason="macOS project runner required"
)
CODE = "package/compute.py"
TASK = {
    "package/__init__.py": "",
    CODE: "from helper import bonus\n\ndef solve(payload):\n    return payload + bonus()\n",
    "helper.py": "def bonus():\n    return 0\n",
    "score.py": """def evaluate(run, data):
    score=run(data["x"])
    return {"valid":True,"score":score,"direction":"max","metrics":{"cost":score},
            "feedback":"development" if data["x"]==3 else "holdout"}
""",
    "dev.json": '{"x":3,"unused":"private developer input"}',
    "hold.json": '{"x":14,"unused":"private holdout"}',
    "notes.md": "unrelated project text",
}


def configured(meta, config=None):
    return (
        meta["config"]
        | {
            "goal": "maximize",
            "description": "example",
            "direction": "max",
            "targets": [CODE + "#function:solve", "helper.py#module"],
            "test": "hold.json",
            "guards": {"cost": "min"},
        }
        | (config or {})
    )


def inspect_and_plan(app, *, config=None, limit=5, strategy=None):
    meta = app.write("/api/projects/inspect", {"files": TASK.copy()})
    cfg = configured(meta, config)
    plan = app.write(
        "/api/projects/plan",
        {
            "snapshot": meta["snapshot"],
            "trusted": True,
            "config": cfg,
            "strategy": strategy or PRESETS["quick"] | {"iterations": 2},
            "limit": limit,
        },
    )
    assert plan["baseline"]["score"] == 3
    return {"ticket": plan["ticket"], "confirm": plan["token"], "consent": True}


@pytest.fixture
def app(tmp_path, monkeypatch):
    cli = tmp_path / "fake"
    cli.write_text(
        f"#!{sys.executable} -S\n"
        + r"""import json,sys,pathlib
model=sys.argv[sys.argv.index("--model")+1]
with pathlib.Path(__file__).with_name("models").open("a") as log:
    print(model,file=log)
prompt=sys.stdin.read()
payload=json.loads(prompt.splitlines()[-1])
pathlib.Path(__file__).with_name(payload["id"]+".stdin").write_text(prompt)
i=int(payload["id"][1:])
edits={"helper.py#module":"def bonus():\n    return %d\n"%i,
       "package/compute.py#function:solve":"def solve(payload):\n    return payload + bonus() + %d\n"%i}
if i==1:
    edits["score.py#module"]="pass\n"
if "researchContext" in payload:
    research=dict(observation="基线",mechanism="改变更新",expected="改进")
    if i==3:
        edits={k:v.replace("3","2").replace("return ","return  ") for k,v in edits.items()}
    response=json.dumps(dict(hypothesis="test",changes=edits,research=research))
else:
    response=json.dumps(dict(hypothesis="test",changes=edits))
print(json.dumps(dict(type="thread.started",thread_id="local")))
print(json.dumps(dict(type="turn.started",model=model if i==2 else None)))
print(json.dumps(dict(type="item.completed",item=dict(type="agent_message",text=response))))
print(json.dumps(dict(type="turn.completed",usage=dict(output_tokens=5))))
"""
    )
    cli.chmod(0o700)
    monkeypatch.setattr(
        workspace, "codex", lambda name: CodexAgent(model=name, executable=str(cli))
    )
    return Workspace(tmp_path / "repo", tmp_path / "data", None)


def test_project_end_to_end(app, tmp_path, monkeypatch):
    monkeypatch.delenv(routing.ENV, raising=False)
    monkeypatch.setattr(routing, "randbits", lambda _: 4)
    request = inspect_and_plan(app)
    monkeypatch.setenv(routing.ENV, "invalid")
    with pytest.raises(Problem):
        app.write("/api/projects/start", request)
    with pytest.raises(Problem):
        app.write("/api/projects/start", request | {"confirmLimit": 4})
    run = app.write("/api/projects/start", request | {"confirmLimit": 5})
    app.projects.worker.join(timeout=20)
    assert app.projects.active is None
    with pytest.raises(Problem):
        app.write("/api/projects/start", request | {"confirmLimit": 5})
    path = app.projects.folder(run["id"])
    record = history.load(path)
    assert record["status"] == "completed"
    assert record["stopReason"] == "iterations"
    expected = ["gpt-6.2-sol", "gpt-6.1-terra", "gpt-6.1-terra"]
    assert (tmp_path / "models").read_text().splitlines() == expected
    assert [e["requestedModel"] for e in record["events"]] == expected
    receipts = [
        history.select(path, record, e["id"])["receipt"] for e in record["events"]
    ]
    assert [r["requested_model"] for r in receipts] == expected
    assert [r["model"] for r in receipts] == [None, "gpt-6.1-terra", None]
    assert [r["verdict"] for r in record["events"]] == [
        "invalid_response",
        "promoted",
        "promoted",
    ]
    assert record["frozen"] == record["best"] == "P03"
    assert record["selected"] == "P00"
    assert record["testReport"]["reason"] == "保护指标退化 · cost"
    last = history.select(path, record, "P03")
    assert set(last["sources"]) == {CODE, "helper.py"}
    assert "helper.py" in last["diff"] and CODE in last["diff"]
    receipt = last["receipt"]
    assert receipt["usage"]["output_tokens"] == 5
    prompt = receipt["prompt"]
    assert "development" not in prompt
    payload = json.loads(prompt.splitlines()[-1])
    assert payload["readOnly"] == record["proposalContext"]
    feedback = payload["feedback"][-1]
    assert feedback["score"] == record["events"][1]["evaluation"]["score"]
    assert "feedback" not in feedback
    for phrase in (
        "holdout",
        "private developer",
        "score.py",
        "unused",
        "unrelated project text",
        "def evaluate",
        "cost",
    ):
        assert phrase not in prompt
    check = app.write("/api/projects/verify", run)
    assert check == {"verified": True}
    with zipfile.ZipFile(io.BytesIO(history.download(path, record, "P03"))) as z:
        assert set(z.namelist()) == set(TASK) | {"rsi.json"}
        manifest = json.loads(z.read("rsi.json"))
        assert manifest["guards"] == {"cost": "min"}
        assert manifest["searchGuards"] == {}
        assert z.read("score.py").decode() == TASK["score.py"]
        assert z.read("hold.json").decode() == TASK["hold.json"]
        assert z.read("helper.py").decode() != TASK["helper.py"]
    # Reseal a detail to exercise receipt validation beyond the outer digest.
    original = history.select(path, record, "P02")
    altered = original | {
        "receipt": original["receipt"] | {"usage": {"input_tokens": True}}
    }
    save(path / "P02.json", altered)
    events = [r.copy() for r in record["events"]]
    events[1]["detailHash"] = digest(altered)
    history.store(path, record | {"events": events})
    with pytest.raises(Problem):
        app.write("/api/projects/verify", run)
    save(path / "P02.json", original)
    broken = record["modelPolicy"] | {"weights": {"gpt-6.1-terra": 100}}
    history.store(path, record | {"modelPolicy": broken})
    with pytest.raises(Problem):
        app.write("/api/projects/verify", run)
    record["events"][-1]["parent"] = "P01"
    history.store(path, record)
    with pytest.raises(Problem):
        app.write("/api/projects/verify", run)


def test_zero_calls_if_target_reached(app):
    request = inspect_and_plan(app, limit=2, strategy=PRESETS["quick"] | {"target": 3})
    run = app.write("/api/projects/start", request)
    app.projects.worker.join(timeout=10)
    record = history.load(app.projects.folder(run["id"]))
    assert record["stopReason"] == "target" and record["events"] == []
    assert record["testReport"] is None
    assert app.write("/api/projects/verify", run) == {"verified": True}


def test_stop_in_project_prompt_seals_holdout(app, monkeypatch):
    entered = Event()
    resume = Event()
    original = search.Trial.request

    def pause(trial, i):
        prepared = original(trial, i)
        entered.set()
        assert resume.wait(8)
        return prepared

    monkeypatch.setattr(search.Trial, "request", pause)
    run = app.write("/api/projects/start", inspect_and_plan(app, limit=2))
    try:
        assert entered.wait(8)
        assert app.write("/api/projects/stop", run) == {"ok": True}
    finally:
        resume.set()
        app.projects.worker.join(timeout=10)
    record = history.load(app.projects.folder(run["id"]))
    assert record["stopReason"] == "manual" and record["events"] == []
    assert record["testReport"] is None
    assert app.write("/api/projects/verify", run) == {"verified": True}


def test_duplicate_and_untrusted_inputs(app):
    with pytest.raises(Problem):
        inspect_and_plan(app, config={"test": "dev.json"})
    with pytest.raises(Problem):
        app.write("/api/projects/plan", {"trusted": False})
    with pytest.raises(Problem):
        app.write("/api/projects/inspect", {"id": "/tmp"})
    with pytest.raises(ValueError):
        scope.directory(app.root)


def test_all_project_archives(monkeypatch):
    monkeypatch.setenv(routing.ENV, "invalid")
    completed = 0
    real = []
    quick_starts = {
        "7680723893354f45abc5cd8dd7d19684": "52a56332a9688374c259bc70ffeeb628de8f53229477e7b8e6b21f53b9e8660a",
        "7cda31c228434c61a57b52d875893468": "092cfcaa48f144cce8064a3c17777bfecc33c74b4bdeb9257241621c09135cdf",
    }
    for folder in history.BUNDLED.iterdir():
        if not folder.is_dir():
            continue
        record = history.load(folder)
        if folder.name in quick_starts:
            # Pin the verified timed runs and every linked file without rerunning solvers.
            assert digest(record) == quick_starts.pop(folder.name)
            assert record["status"] == "completed" and record["mode"] == "codex"
            assert record["limit"] == record["confirmedLimit"] == 200
            assert record["strategy"]["seconds"] == 3000
            history.snapshot(folder, record)
            history.select(folder, record, "P00")
            for event in record["events"]:
                history.select(folder, record, event["id"])
            continue
        assert search.verify(folder) == {"verified": True}
        if record["mode"] == "codex":
            real.append(record["id"])
            if record["id"] == "32a8ed3cee64408787c85da44c5f2b09":
                assert record["best"] == record["frozen"] == record["selected"] == "P08"
                assert len(record["events"]) == 10
                assert all(e["evaluation"]["valid"] for e in record["events"])
                assert record["events"][8]["parent"] == "P06"
                assert record["events"][7]["parent"] == "P05"
                assert record["events"][-1]["verdict"] == "tie"
                assert "searchGuards" not in record["config"]
                assert record["testReport"]["candidate"]["score"] == 144
                assert not (folder / "versions").exists()
                continue
            assert record["best"] == "P02" and record["selected"] == "P00"
            assert record["baseline"]["score"] == 10437.2
            assert record["events"][1]["evaluation"]["score"] == 10388.3
            assert record["testReport"] is None
            continue
        assert record["mode"] == "offline" and record["testReport"]["passed"]
        assert len({x["island"] for x in record["events"]}) >= 2
        assert any(x["migrant"] for x in record["events"])
        assert record["events"][2]["verdict"] == "invalid_response"
        completed += 1
    assert not quick_starts
    assert completed == 3
    assert sorted(real) == [
        "32a8ed3cee64408787c85da44c5f2b09",
        "63f752bca03c453db3e0aac6a1aa9a8a",
    ]


def test_full_project_limit_counts_files_excluded_from_worker(app, monkeypatch):
    padding = 4 * 1024**2 - sum(len(v.encode()) for v in TASK.values())
    for i in range(4):
        size = min(1024**2, padding)
        monkeypatch.setitem(TASK, f"notes{i}.txt", "x" * size)
        padding -= size
    with pytest.raises(Problem, match="4 MiB"):
        inspect_and_plan(app, limit=2)
    meta = app.write("/api/projects/inspect", {"files": TASK.copy()})
    cfg = configured(meta) | {"searchGuards": {}}
    manifest = history.delivery_files({}, cfg)["rsi.json"]
    monkeypatch.setitem(
        TASK, "notes3.txt", TASK["notes3.txt"][: -len(manifest.encode())]
    )
    run = app.write("/api/projects/start", inspect_and_plan(app, limit=2))
    app.projects.worker.join(timeout=15)
    record = history.load(app.projects.folder(run["id"]))
    assert record["stopReason"] == "calls"
    package = history.download(app.projects.folder(run["id"]), record, "P00")
    with zipfile.ZipFile(io.BytesIO(package)) as z:
        assert sum(info.file_size for info in z.infolist()) == 4 * 1024**2
    assert [e["verdict"] for e in record["events"]] == ["invalid_response"] * 2
    assert app.write("/api/projects/verify", run) == {"verified": True}


def test_unexpected_model_stops_with_a_replayable_receipt(app, tmp_path, monkeypatch):
    monkeypatch.setenv(routing.ENV, "gpt-6.2-astra")
    cli = tmp_path / "fake"
    cli.write_text(
        cli.read_text().replace(
            'thread_id="local"', 'thread_id="local",model="gpt-unexpected"'
        )
    )
    run = app.write("/api/projects/start", inspect_and_plan(app, limit=2))
    app.projects.worker.join(timeout=15)
    path = app.projects.folder(run["id"])
    record = history.load(path)
    assert record["stopReason"] == "cli_error"
    assert (tmp_path / "models").read_text().splitlines() == ["gpt-6.2-astra"]
    assert len(record["events"]) == 1 and record["selected"] == "P00"
    receipt = history.select(path, record, "P01")["receipt"]
    assert receipt["model"] == "gpt-unexpected" and receipt["response"] is None
    assert app.write("/api/projects/verify", run) == {"verified": True}


def test_uv_environment_survives_controller_and_replay(app):
    files = TASK | {
        "pyproject.toml": '[project]\ndependencies = ["idna==3.22"]\n',
        CODE: "import idna\nassert idna.encode('local') == b'local'\n" + TASK[CODE],
    }
    meta = app.write("/api/projects/inspect", {"files": files})
    cfg = meta["config"] | {
        "direction": "max",
        "description": "compute",
        "goal": "maximize",
        "targets": [CODE + "#function:solve", "helper.py#module"],
        "test": "hold.json",
    }
    body = {
        "config": cfg,
        "snapshot": meta["snapshot"],
        "trusted": True,
        "strategy": PRESETS["quick"] | {"iterations": 2},
        "limit": 3,
    }
    for key in ({}, {"approvedDependencies": ["idna==3.21"]}):
        with pytest.raises(Problem, match="确认项目依赖"):
            app.write("/api/projects/plan", body | key)
    plan = app.write(
        "/api/projects/plan", body | {"approvedDependencies": ["idna==3.22"]}
    )
    run = app.write(
        "/api/projects/start",
        {"ticket": plan["ticket"], "confirm": plan["token"], "consent": True},
    )
    app.projects.worker.join(timeout=25)
    path = app.projects.root / run["id"]
    record = history.load(path)
    assert record["status"] == "completed"
    assert record["selected"] == "P03"
    assert record["testReport"]["passed"]
    assert app.write("/api/projects/verify", run) == {"verified": True}
    with zipfile.ZipFile(io.BytesIO(history.download(path, record, "P03"))) as z:
        assert z.read("pyproject.toml").decode() == files["pyproject.toml"]
        assert "environment" not in json.loads(z.read("rsi.json"))
        restored = {name: z.read(name).decode() for name in z.namelist()}
    imported = app.write("/api/projects/inspect", {"files": restored})
    assert imported["config"] == cfg | {"searchGuards": {}}
    assert imported["intake"]["environment"]["dependencies"] == ["idna==3.22"]


def test_project_new_best_followup_is_sent_and_replayed(app):
    strategy = PRESETS["standard"] | {
        "iterations": 3,
        "migrationRate": 0,
        "followNewBest": True,
    }
    run = app.write(
        "/api/projects/start",
        inspect_and_plan(app, limit=4, strategy=strategy),
    )
    app.projects.worker.join(timeout=20)
    path = app.projects.folder(run["id"])
    record = history.load(path)
    assert record["strategy"] == strategy and record["stopReason"] == "iterations"
    followups = [e for e in record["events"] if e.get("parentSelection")]
    (followup,) = followups
    assert followup["parentSelection"] == "newBestFollowup"
    assert (followup["id"], followup["parent"]) == ("P03", "P02")
    assert (followup["fromIsland"], followup["island"], followup["migrant"]) == (
        2,
        3,
        False,
    )
    receipt = history.select(path, record, "P03")["receipt"]
    context = json.loads(receipt["prompt"].splitlines()[-1])
    assert context["parent"] == "P02" and context["parentScore"] == 7
    assert search.verify(path) == {"verified": True}
    followup.pop("parentSelection")
    history.store(path, record)
    with pytest.raises(ValueError):
        search.verify(path)


def test_project_quality_context_authorization_wire_and_replay(
    app, tmp_path, monkeypatch
):
    monkeypatch.setitem(
        TASK,
        CODE,
        TASK[CODE]
        + "\ndef outside_scope():\n    return 'UNAUTHORIZED_SOURCE_SENTINEL'\n",
    )
    strategy = PRESETS["standard"] | {
        "qualitySearch": True,
        "iterations": 3,
        "migrationRate": 0,
    }
    meta = app.write("/api/projects/inspect", {"files": TASK.copy()})
    plan = app.write(
        "/api/projects/plan",
        {
            "snapshot": meta["snapshot"],
            "trusted": True,
            "config": configured(meta),
            "strategy": strategy,
            "limit": 4,
        },
    )
    assert plan["qualityContext"] == {"version": 1, "referenceLimit": 4}
    assert json.loads(plan["promptPreview"].splitlines()[-1])["qualitySearch"] == {
        "version": 1,
        "references": [],
        "ancestry": [],
        "guidance": None,
    }
    with pytest.raises(Problem):
        app.write(
            "/api/projects/start",
            {"ticket": plan["ticket"], "confirm": "changed", "consent": True},
        )
    run = app.write(
        "/api/projects/start",
        {"ticket": plan["ticket"], "confirm": plan["token"], "consent": True},
    )
    app.projects.worker.join(timeout=20)
    path = app.projects.folder(run["id"])
    record = history.load(path)
    assert record["status"] == "completed"
    assert record["stopReason"] == "iterations"
    assert [event["verdict"] for event in record["events"]] == [
        "invalid_response",
        "promoted",
        "promoted",
        "promoted",
    ]
    assert (tmp_path / "P01.stdin").read_text() == plan["promptPreview"]
    contexts = []
    for event in record["events"]:
        version = event["id"]
        prompt = (tmp_path / (version + ".stdin")).read_text()
        receipt = history.select(path, record, version)["receipt"]
        assert receipt["prompt"] == prompt
        assert sha256(prompt.encode()).hexdigest() == event["promptSha256"]
        assert all(
            forbidden not in prompt
            for forbidden in (
                "UNAUTHORIZED_SOURCE_SENTINEL",
                "private developer",
                "private holdout",
                "unrelated project text",
                "def evaluate",
                "score.py",
                "hold.json",
                "development",
            )
        )
        context = json.loads(prompt.splitlines()[-1])
        contexts.append(context)
        references = context["qualitySearch"]["references"]
        assert event["referenceIds"] == [ref["id"] for ref in references]
        assert all(
            ref["id"] != event["parent"] and ref["id"] != "P01" for ref in references
        )
    p03 = contexts[2]
    assert p03["parent"] == "P02"
    assert p03["parentScore"] == 7
    assert p03["qualitySearch"]["guidance"] is None
    assert p03["qualitySearch"]["ancestry"][0]["id"] == "P02"
    assert p03["feedback"][0]["verdict"] == "invalid_response"
    assert p03["feedback"][0]["score"] is None
    assert any(
        ref["score"] == 3 and "parent/helper.py#module" in ref["diff"]
        for ref in p03["qualitySearch"]["references"]
    )
    assert search.verify(path) == {"verified": True}
    # Alter the claimed wire content and re-seal the receipt and the record.
    original = history.select(path, record, "P03")
    prompt = original["receipt"]["prompt"].replace(
        "parent/helper.py", "other/helper.py"
    )
    changed = original | {
        "receipt": original["receipt"]
        | {"prompt": prompt, "prompt_sha256": sha256(prompt.encode()).hexdigest()}
    }
    assert prompt != original["receipt"]["prompt"]
    save(path / "P03.json", changed)
    record["events"][2].update(
        detailHash=digest(changed), promptSha256=sha256(prompt.encode()).hexdigest()
    )
    history.store(path, record)
    with pytest.raises(ValueError):
        search.verify(path)


def test_project_quality_guidance_and_guard_projection():
    events = [
        {"id": "P01", "parent": "P00", "verdict": "duplicate"},
        {
            "id": "P02",
            "parent": "P00",
            "verdict": "invalid_candidate",
            "evaluation": {
                "valid": False,
                "feedback": "PRIVATE_EVALUATOR_OUTPUT",
                "searchGuard": {
                    "observedScore": -12,
                    "failures": [{"name": "PRIVATE_CASE"}],
                },
            },
        },
    ]
    start = {"id": "P03", "parent": "P00"}
    context, feedback = quality.sample({"events": events}, start, {}, [])
    assert context["guidance"] is not None
    assert feedback[-1] == {
        "id": "P02",
        "parent": "P00",
        "verdict": "invalid_candidate",
        "score": None,
        "failure": "search_guard",
        "observedScore": -12,
    }
    followup, _ = quality.sample(
        {"events": events},
        start | {"parentSelection": "newBestFollowup"},
        {},
        [],
    )
    assert followup["guidance"] is None


def test_project_quality_worker_rejects_rewritten_prompt_before_provider(
    tmp_path, monkeypatch
):
    cfg = {"targets": ["helper.py#module"], "evaluator": "score.py:evaluate"}
    files = {"helper.py": TASK["helper.py"]}
    packed = worker.pack(scope.preview(files, cfg))
    grant = {
        "config": cfg,
        "prompt": "rewritten",
        "promptSha256": sha256(b"approved").hexdigest(),
    }
    monkeypatch.setattr(worker, "context", lambda _: (grant, files, files))

    class NoProvider:
        def request(self, prompt, decode):
            pytest.fail("the provider must not receive a rewritten prompt")

    client = worker.Client({}, folder=tmp_path, agent=NoProvider())
    with pytest.raises(ValueError, match="授权摘要"):
        asyncio.run(
            client.generate_with_context("", [{"role": "user", "content": packed}])
        )


@pytest.mark.parametrize("study", [None, batch.SPEC, gh_distance.B.SPEC])
def test_project_quality_screening_projects_only_registered_development_outcomes(study):
    row = {
        "vehicles": 4,
        "distance": 12.3,
        "name": "PRIVATE_INSTANCE",
        "routes": ["PRIVATE_ROUTE"],
        "feedback": "PRIVATE_EVALUATOR",
    }
    partial = {
        "valid": False,
        "score": None,
        "searchGuard": {
            "observedScore": 777,
            "failures": [{"instance": "PRIVATE_INSTANCE"}],
        },
        "artifacts": {
            "complete": False,
            "instances": [row],
            "stages": [
                {
                    "phase": "screen",
                    "status": "guard",
                    "count": 1,
                    "reason": "PRIVATE_STAGE_REASON",
                }
            ],
            "comparison": {"meanGainPct": -90},
        },
    }
    full = {
        "valid": True,
        "score": 70,
        "artifacts": {
            "complete": True,
            "instances": [row] * 6,
            "stages": [{"phase": "full", "status": "passed", "count": 6}],
            "comparison": {"meanGainPct": 10},
        },
    }
    record = {
        **({"study": study} if study else {}),
        "proposalContext": {},
        "events": [
            {
                "id": "P01",
                "parent": "P00",
                "verdict": "invalid_candidate",
                "evaluation": partial,
            },
            {"id": "P02", "parent": "P00", "verdict": "promoted", "evaluation": full},
        ],
    }
    prompt, _ = search.quality_prompt(
        record,
        {"id": "P03", "parent": "P02"},
        {},
        [],
        {
            "description": "example",
            "goal": "minimize",
            "direction": "min",
            "entry": "solver.py:solve",
        },
        70,
        bool(study and study.get("objective") == "totalDistance"),
    )
    assert "PRIVATE_" not in prompt
    payload = json.loads(prompt.splitlines()[-1])
    first, second = payload["feedback"]
    assert first["score"] is None and first["failure"] == "search_guard"
    assert second["score"] == 70
    if study is None:
        assert "screening" not in first and "screening" not in second
        assert first["observedScore"] == 777
        return
    assert "observedScore" not in first and "777" not in prompt
    assert (
        "Only complete valid evaluations"
        in payload["qualitySearch"]["screeningMeaning"]
    )
    assert first["screening"] == {
        "phase": "screen",
        "status": "guard",
        "assessed": 1,
        "complete": False,
        "errors": [],
        "vehicles": [4],
        "distance": [12.3],
    }
    assert second["screening"]["assessed"] == 6 and second["screening"]["complete"]
    if study.get("objective") == "totalDistance":
        assert second["screening"]["meanGainPct"] == 10


def test_adaptive_plan_receipt_and_strict_phase_replay(app, tmp_path):
    strategy = PRESETS["quick"] | {"qualitySearch": True, "searchMode": "adaptive"}
    request = inspect_and_plan(app, strategy=strategy, limit=3)
    plan = app.projects.pending[2]
    assert plan["qualityContext"]["version"] == 5
    run = app.write("/api/projects/start", request)
    app.projects.worker.join(timeout=20)
    folder = app.projects.folder(run["id"])
    record = history.load(folder)
    assert record["stopReason"] == "calls"
    assert (tmp_path / "P01.stdin").read_text() == plan["promptPreview"]
    for event in record["events"]:
        prompt = (tmp_path / (event["id"] + ".stdin")).read_text()
        context = json.loads(prompt.splitlines()[-1])["qualitySearch"]
        assert context["version"] == event["promptVersion"] == 5
        assert (
            context["explorationType"]
            == event["explorationType"]
            == event["phaseDecision"]["task"]
        )
        assert context["guidance"] is None
        assert not any(
            field in prompt
            for field in ("phaseDecision", "private holdout", "private developer input")
        )
    assert search.verify(folder) == {"verified": True}
    duplicate = record["events"][2]
    assert duplicate["verdict"] == "duplicate" and duplicate["evaluation"] is None
    assert duplicate["research"]["observation"]["verdict"] == "duplicate"
    assert not duplicate["hasVersion"] and duplicate["id"] not in record["elites"]
    record["events"][1]["phaseDecision"]["remaining"] += 1
    history.store(folder, record)
    with pytest.raises(ValueError):
        search.verify(folder)


def test_legacy_adaptive_plan_and_unknown_policy(app):
    strategy = PRESETS["quick"] | {"qualitySearch": True, "searchMode": "adaptive"}
    meta = app.write("/api/projects/inspect", {"files": TASK.copy()})
    config = configured(meta)
    legacy = {"version": 3, "referenceFormat": "mechanisms", "referenceLimit": 4}
    old = search.prepare(
        TASK, config, strategy, 4, replay_record={"qualityContext": legacy}
    )
    assert old["qualityContext"] == legacy
    assert search.prepare(TASK, config, strategy, 4, replay_record=old) == old
    repeated = {"parent": "P00", "verdict": "duplicate", "phase": "finished"}
    events = [repeated | {"id": label} for label in ("P01", "P02")]
    start = {"id": "P03", "parent": "P00", "island": 1}

    def sample(plan):
        return search.quality_prompt(
            plan | {"events": events}, start, plan["preview"], [], config, 3, False
        )

    prompt, details = sample(old)
    assert details["promptVersion"] == 3 and details["explorationType"] == "independent"
    assert "phaseDecision" not in details
    assert "Try a different" in prompt
    current = search.prepare(TASK, config, strategy, 4)
    assert "Try a different" not in sample(current)[0]
    assert current["exchangePolicy"] == 1
    assert current["dispatchPolicy"] == 1
    recent = {k: v for k, v in current.items() if k != "dispatchPolicy"}
    result = search.prepare(TASK, config, strategy, 4, replay_record=recent)
    assert result == recent | {"token": result["token"]}
    previous = {k: v for k, v in recent.items() if k != "exchangePolicy"}
    restored = search.prepare(TASK, config, strategy, 4, replay_record=previous)
    assert restored["token"] != current["token"]
    assert restored == previous | {"token": restored["token"]}
    assert search.prepare(TASK, config, strategy, 4, replay_record=restored) == restored
    for bad in (
        old | {"researchPolicy": 1},
        current | {"researchPolicy": True},
        current | {"exchangePolicy": True},
        current | {"dispatchPolicy": True},
        previous | {"dispatchPolicy": 1},
        old | {"exchangePolicy": 1},
    ):
        with pytest.raises(ValueError):
            search.prepare(TASK, config, strategy, 4, replay_record=bad)
    for bad in (legacy | {"version": 6}, legacy | {"referenceLimit": 20}):
        with pytest.raises(ValueError):
            search.prepare(
                TASK, config, strategy, 4, replay_record=old | {"qualityContext": bad}
            )
