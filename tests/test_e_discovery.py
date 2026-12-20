"""Local OpenEvolve runs with synthetic evidence, no external API or test data."""

import asyncio
import json
import sys
from hashlib import sha256

import pytest
from openevolve.database import Program
from test_gh_c_platform import _cases_for_development

from algo_rsi.agent import CodexAgent, routing
from algo_rsi.custom.islands import Search
from algo_rsi.custom.strategy import PRESETS
from algo_rsi.experiment.records import digest, now
from algo_rsi.projects import (
    discovery,
    gh_b,
    gh_e,
    gh_e_discovery,
    gh_e_runner,
    history,
    scope,
    search,
    worker,
)


def fake_solve(case, source, *, vehicle_cap, deadline):
    regression = "value = 8" in source["policy.py"] and case["name"] == "mock-0"
    routes = (
        [list(range(1, 501)), list(range(501, 1001))]
        if regression
        else [list(range(1, 1001))]
    )
    return gh_e_runner._select(
        case,
        gh_e._judge().parse(case),
        [(10, routes)],
        {"iterations": 7},
        500,
        None,
        vehicle_cap,
    )


@pytest.mark.parametrize(
    "mode", ["legacy", "quality", "adaptive", "parallel", "narrow"]
)
def test_native_sampler_through_worker_and_mock_cli(tmp_path, monkeypatch, mode):
    parallel = mode == "parallel"
    if parallel:
        monkeypatch.delenv("ALGO_RSI_CANDIDATE_WORKERS", raising=False)
    else:
        monkeypatch.setenv("ALGO_RSI_CANDIDATE_WORKERS", "1")
    files, cfg = gh_e._reference()
    if mode == "narrow":
        cfg = cfg | {"targets": ["policy.py#function:parameters"]}
    placeholder = json.dumps([{"case": "NEVER_OPEN"}])
    files = files | {cfg["test"]: placeholder}
    monkeypatch.setattr(gh_e, "PROJECT_SHA", digest(files))
    monkeypatch.setattr(gh_e, "TEST_SHA", sha256(placeholder.encode()).hexdigest())
    monkeypatch.setattr(gh_b, "_cases", _cases_for_development)
    monkeypatch.setattr(gh_e_runner, "check_environment", lambda: None)
    monkeypatch.setattr(gh_e_runner, "solve", fake_solve)
    evaluator = tmp_path / "mock_evaluator.py"
    evaluator.write_text(f"""from algo_rsi.projects import gh_b, gh_e_runner
from algo_rsi.projects.worker import evaluate as real_evaluate
from test_e_discovery import _cases_for_development, fake_solve

def evaluate(program_path, *, directory):
    gh_b._cases = _cases_for_development
    if not {parallel}:
        gh_e_runner.solve = fake_solve
        return real_evaluate(program_path, directory=directory)
    from threading import Barrier
    from time import sleep
    group = Barrier(6, timeout=3)
    def synthetic_batch(*args, **kwargs):
        group.wait()
        sleep(.25)
        return fake_solve(*args, **kwargs)
    gh_e_runner.solve = synthetic_batch
    return real_evaluate(program_path, directory=directory)
""")
    original = search.controller_for

    def mock_worker(folder, algorithm, db, client, path, provider, length, **options):
        assert path == worker.__file__
        return original(
            folder, algorithm, db, client, str(evaluator), provider, length, **options
        )

    monkeypatch.setattr(search, "controller_for", mock_worker)
    cli = tmp_path / "local-cli"
    cli.write_text(
        f"#!{sys.executable} -S\n"
        + r"""import json, sys
from pathlib import Path
prompt = sys.stdin.read()
experiment = json.loads(prompt.split("Task and anonymized development evidence\n",1)[1].split("\n",1)[0])
label = experiment["id"]
Path(__file__).with_name(label).write_text(prompt)
if label == "P01":
    edits = [
        {"region":"algorithm.py#module","before":"run.iterate()","after":"operators.perform(run)"},
        {"region":"operators.py#module","before":"def remove(","after":"def perform(run):\n    run.iterate()\n\ndef remove("},
    ]
elif label == "P02":
    edits = [{"region":"policy.py#module","before":"return 32, 10, 40, 1","after":"value = 8\n    return 32, value, 40, 1"}]
else:
    edits = [{"region":"policy.py#module","before":"return 32, 10, 40, 1","after":"return 35, 10, 40, 1"}]
response = {"hypothesis": "离线测试调整初始流程" if label=="P01" else "离线测试调整参数", "edits": edits}
if "policy.py#function:parameters" in prompt:
    del response["edits"]
    response["changes"] = {"policy.py#function:parameters":
        "def parameters(customers, mean_window):\n    return %d, 10, 40, 1\n" % (32 + int(label[1:]))}
if "researchContext" in experiment:
    memories=experiment["researchContext"]["memories"]
    if label=="P01":
        assert memories==[]
    elif label=="P02" and experiment["explorationType"]!="independent" and memories:
        assert any(d["id"]=="P01" for d in memories)
    response["research"]=dict(observation="初次尝试" if label=="P01" else "参照已完成评测",mechanism="调整更新流程",expected="改善解质量")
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
    strategy = json.loads(files["strategy.json"])["strategy"]
    quality_search = mode != "legacy"
    if quality_search:
        strategy |= {"qualitySearch": True}
    adaptive = mode in ("adaptive", "parallel", "narrow")
    if adaptive:
        # A seeded first task different from the historical fixed opening.
        strategy |= {"searchMode": "adaptive", "seed": 7}
    policy = routing.snapshot()
    plan = search.prepare(
        files, cfg, strategy, 8 if adaptive else 3, model_policy=policy
    )
    folder = tmp_path / ("a" * 32)
    record = search.begin(folder, files, plan)
    trial = search.Trial(
        folder,
        files,
        record,
        {k: CodexAgent(model=k, executable=str(cli)) for k in policy["weights"]},
    )

    def admit(event):
        event["at"] = now()
        return True

    asyncio.run(trial.run(admit, lambda: None))
    assert record["stopReason"] == "calls" and record["selected"] == "P00"
    if mode == "narrow":
        assert len(record["events"]) == 8
        assert (tmp_path / "P01").read_text() == plan["promptPreview"]
        assert any(e["referenceIds"] for e in record["events"])
        assert any(e["explorationType"] == "independent" for e in record["events"])
        for event in record["events"]:
            version = history.select(folder, record, event["id"])
            sent = (tmp_path / event["id"]).read_text()
            assert sent == version["receipt"]["prompt"]
            assert "policy.py#function:parameters" in sent
            assert not any(
                hidden in sent
                for hidden in (
                    "policy.py#module",
                    "operators.py#module",
                    "algorithm.py#module",
                    "def construct(",
                    "class Run",
                    "NEVER_OPEN",
                )
            )
            if event["explorationType"] == "independent":
                assert "def parameters(customers, mean_window): ..." in sent
                assert "10, 40, 1" not in sent
            assert event["verdict"] == "tie"
            assert version["sources"].keys() == {"policy.py"}
        assert search.verify(folder) == {"verified": True}
        return
    a, b, c = record["events"][:3]
    assert [e["verdict"] for e in record["events"][:3]] == [
        "tie",
        "invalid_candidate",
        "tie",
    ]
    assert a["changeLevel"] == "L4" and "operators.py:perform" in a["changedComponents"]
    if adaptive:
        assert all(e["selectionEvidence"]["sampledAfter"] == 0 for e in (a, b, c))
        assert all(e["parent"] == "P00" and e["referenceIds"] == [] for e in (a, b, c))
    else:
        assert b["referenceIds"] == ["P01"]
        assert c["referenceIds"] == (["P00"] if quality_search else ["P01"])
    assert "P02" not in record["elites"] and c["changeLevel"] == "L1"
    for event in record["events"]:
        receipt = history.select(folder, record, event["id"])["receipt"]
        sent = (tmp_path / event["id"]).read_text()
        assert sent == receipt["prompt"]
        assert (
            sha256(sent.encode()).hexdigest()
            == event["promptSha256"]
            == receipt["prompt_sha256"]
        )
        assert not any(
            leak in sent
            for leak in (
                "mock-0",
                "NEVER_OPEN",
                "judge.py",
                "test.json",
                "NODE_COORD_SECTION",
                "独立测试集",
            )
        )
    assert (tmp_path / "P01").read_text() == plan["promptPreview"]
    if parallel:
        assert record["candidateWorkers"] == 2
        assert record["study"]["workers"] == 6 and record["study"]["seconds"] == 5
        assert record["solveSlots"] == 1
        first, second = sorted(
            (a["execution"], b["execution"]), key=lambda x: x["slotStart"]
        )
        assert (
            second["waitStart"]
            < first["solveEnd"]
            <= first["slotEnd"]
            <= second["slotStart"]
        )
        assert second["solveEnd"] - second["solveStart"] >= 0.25
        assert b["dispatchedAfter"] == 0
        assert "离线测试调整初始流程" not in (tmp_path / "P02").read_text()
    else:
        assert "离线测试调整初始流程" in (tmp_path / "P02").read_text()
    assert any(
        '"violations":[{"cap":1,"case":1,"vehicles":2}]'
        in (tmp_path / e["id"]).read_text()
        for e in record["events"][2:]
    )
    if adaptive:
        after_window = [
            e
            for e in record["events"]
            if e["selectionEvidence"]["sampledAfter"] and e["referenceIds"]
        ]
        assert after_window
        for row in after_window:
            sent = (tmp_path / row["id"]).read_text()
            for ref in row["references"]:
                if ref["id"] in row["referenceIds"]:
                    assert ref["sourceSha256"] in sent
        assert plan["researchPolicy"] == 1
        assert a["research"]["claim"]["mechanism"] == "调整更新流程"
        assert b["research"]["claim"]["observation"] == "参照已完成评测"
        assert b["research"]["observation"]["valid"] is False
        assert plan["qualityContext"]["version"] == 5
        assert a["explorationType"] == "innovation"
        for event in record["events"]:
            assert event["promptVersion"] == 6
            sent = (tmp_path / event["id"]).read_text()
            assert "phaseDecision" not in sent
            assert "Try a different" not in sent
            assert event["phaseDecision"]["task"] == event["explorationType"]
            assert f'"explorationType":"{event["explorationType"]}"' in sent
        assert (
            b["phaseDecision"]["weights"][2] == 0
        )  # No initial inspirations to combine.
    elif quality_search:
        assert plan["qualityContext"]["version"] == 1
        assert all(event["promptVersion"] == 2 for event in record["events"])
        sent = (tmp_path / "P02").read_text()
        assert '"caseComparison":[{"case":1,"referenceDistanceDelta":0.0}' in sent
        assert "Case numbers are anonymized development positions" in sent
        assert "Try a different" in (tmp_path / "P03").read_text()
    else:
        assert "qualityContext" not in plan
        assert all(event["promptVersion"] == 1 for event in record["events"])
        assert "caseComparison" not in (tmp_path / "P02").read_text()
    assert search.verify(folder) == {"verified": True}
    if adaptive:
        c["phaseDecision"]["reason"] = "tampered"
    else:
        c["referenceIds"] = ["P02"]
    history.store(folder, record)
    with pytest.raises(ValueError):
        search.verify(folder)


def _result(at=1):
    row = {
        "valid": True,
        "vehicles": 1,
        "distance": 10,
        "name": "RAW_DATA",
        "runtime_ns": 5 * 10**9,
        "profile": {"iterations": 12, "repair_seconds": 0.7, "RAW_PRIVATE_KEY": 99},
        "observation": {
            "trace": [[10, 120, 1], [at * 10**9, 100, 1]],
            "iterations": 682738419,
        },
        "routes": ["SECRET_ROUTES"],
        "feedback": "EXCEPTION_TEXT",
    }
    return {"valid": True, "score": 60, "artifacts": {"instances": [row] * 6}}


def test_reference_complement_uses_only_anonymous_development_distances():
    parent = _result()
    reference = _result()
    instances = reference["artifacts"]["instances"]
    instances[0] = instances[0] | {"distance": 8}
    instances[1] = instances[1] | {"distance": 13.1}
    assert gh_e_discovery.complement(parent, reference) == [
        {"case": 1, "referenceDistanceDelta": -2},
        {"case": 2, "referenceDistanceDelta": 3.1},
        *({"case": i, "referenceDistanceDelta": 0} for i in range(3, 7)),
    ]


def test_late_parent_grant_reference_tamper_and_redaction():
    files, cfg = gh_e._reference()
    base = _result()
    regions = scope.preview(files, cfg)
    packed = worker.pack(regions)
    ref = Program(
        id="P00:2",
        code=worker.pack(regions | {"policy.py#module": "def addition(): return 42\n"}),
    )
    events = [
        {
            "id": f"P{i:02d}",
            "parent": "P00",
            "verdict": "tie" if i == 1 else "duplicate",
            "hypothesis": f"previous-{i}",
            "evaluation": _result(4) if i == 1 else None,
            "explorationType": "operator",
            "island": 1,
        }
        for i in range(1, 13)
    ]
    record = {
        "strategy": {"seed": 23},
        "proposalContext": gh_e.proposal_context(files, base),
        "baseline": base,
        "events": events,
    }
    start = {"id": "P13", "parent": "P01", "island": 3}
    text, event, grant = discovery.sample(record, start, packed, [("behavior", ref)])
    assert event["referenceIds"] == ["P00"]
    assert all(
        token in text
        for token in (
            'previous-1"',
            '"bestSeconds":4.0',
            '"improvementPoints":1',
            '"secondsWithoutImprovement":1.0',
            "sum of the six development-instance distances",
            "def addition()",
            "interfaces.py",
            "algorithm.search",
        )
    )
    assert not any(
        token in text
        for token in (
            "RAW_DATA",
            "RAW_PRIVATE_KEY",
            "EXCEPTION_TEXT",
            "SECRET_ROUTES",
            "baselineProfileTotals",
            '"iterations":72',
            "682738419",
            "repair_ms",
        )
    )
    baseline_prompt, _, _ = discovery.sample(
        record, {"id": "P01", "parent": "P00", "island": 1}, packed, []
    )
    assert (
        '"baselineProfileTotals":{"iterations":72,"repair_ms":4200}' in baseline_prompt
    )
    assert '"secondsWithoutImprovement":4.0' in baseline_prompt
    assert '"duplicateCount":11' in text
    grant["id"] = start["id"]
    messages = [{"role": "user", "content": packed + "\n" + ref.code}]
    assert discovery.authorized(grant, packed, messages) == text
    with pytest.raises(ValueError, match="stale_parent"):
        discovery.authorized(grant, "changed", messages)
    with pytest.raises(ValueError, match="参考程序"):
        discovery.authorized(
            grant, packed, [{"role": "user", "content": packed + "\nchanged"}]
        )
    grant["sampling"]["experiment"]["parentDistance"] = 30
    with pytest.raises(ValueError, match="摘要"):
        discovery.authorized(grant, packed, messages)


def test_behavior_cells_preserve_equal_score_elites_and_ignore_untrusted_counts():
    early, late = _result(), _result(4)
    early_features = gh_e_discovery.behavior(early)
    late_features = gh_e_discovery.behavior(late)
    assert early_features == {"earlyGain": 1, "lastImprovement": 0.2}
    assert late_features == {"earlyGain": 0, "lastImprovement": 0.8}
    early["artifacts"]["instances"][0]["profile"]["iterations"] = 10**9
    assert gh_e_discovery.behavior(early) == early_features
    db = Search(PRESETS["quick"], "initial", 60, "min", features=early_features)
    db.select(1)
    db.apply(1, "other", late, features=late_features)
    assert len(db.island_feature_maps[0]) == 2
    assert db.selection() == ("P00", ["P00", "P01"])
    db.select(2)
    db.apply(2, "failed", {"valid": False})
    assert "P02" not in db.programs
    parent, refs = db.sample_from_island(0)
    assert len(refs) == 1 and refs[0].code != parent.code


def test_migrants_draw_distinct_island_archive_and_behavior_references():
    def sequence():
        opts = PRESETS["standard"] | {"islands": 2, "migrationInterval": 2, "seed": 2}
        db = Search(
            opts, "P00", 60, "min", features={"earlyGain": 0.2, "lastImprovement": 0.4}
        )
        evidence = []
        for i in range(1, 16):
            label, island = db.select(i)
            metadata = db.lineage()
            parent, refs = db.sample_from_island(island - 1, num_inspirations=4)
            assert label == parent.id.split(":")[0]
            assert len({parent.code, *(p.code for p in refs)}) == len(refs) + 1
            assert refs == [p for _, p in db.references]
            evidence.append(
                (
                    label,
                    metadata["migrant"],
                    [(role, p.id) for role, p in db.references],
                )
            )
            db.apply(
                i,
                f"P{i:02d}",
                {"valid": True, "score": 60 - i},
                features={
                    "earlyGain": (i % 10) / 10,
                    "lastImprovement": (7 * i % 10) / 10,
                },
            )
        return evidence

    run = sequence()
    assert run == sequence()
    assert any(migrated and len(refs) == 4 for _, migrated, refs in run)
    assert {role for _, _, refs in run for role, _ in refs} == {
        "global",
        "neighbor",
        "crossIsland",
        "behavior",
    }


def test_restricted_failure_evidence_and_level_estimates():
    base = _result()
    assert not gh_e_discovery.failures(base, {"valid": False})
    result = _result()
    result["artifacts"]["instances"][0] = {
        "valid": False,
        "error": "RAW ERROR",
        "feedback": "RAW DATA",
    }
    assert gh_e_discovery.failures(base, result) == [{"case": 1, "reason": "runtime"}]
    old = {"policy.py": "def f(a): return a + 1"}
    for new, level in (
        ("def f(a): return a + 2", "L1"),
        ("def f(a): return a - 2", "L2"),
        ("def f(a): return g(a)\ndef g(a): return a", "L3"),
    ):
        assert gh_e_discovery.changes(old, {"policy.py": new})["changeLevel"] == level
