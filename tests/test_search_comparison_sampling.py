"""Exercise the locked native sampler and replay of the two new policies."""

import json
import random
import subprocess
import sys
from copy import deepcopy
from random import Random

import pytest
from openevolve.database import ProgramDatabase

from algo_rsi.custom.adaptive import STRUCTURAL_FEATURE
from algo_rsi.custom.islands import Search
from algo_rsi.custom.native_sampling import _sampling_view, native_sample
from algo_rsi.custom.strategy import PRESETS
from algo_rsi.projects import history, search

pytest_plugins = ("test_project_search",)


def _search(mode, direction, features, **settings):
    return Search(
        PRESETS["standard"]
        | {"qualitySearch": True, "searchMode": mode, "migrationInterval": 2}
        | settings,
        "def solve(x): return x",
        100 if direction == "min" else -100,
        direction,
        features=features,
        request_limit=18,
    )


def _trace(mode, direction, full):
    db = _search(mode, direction, {"early": 0.2, "effort": 0.6} if full else None)
    sign = 1 if direction == "min" else -1
    rows = []
    events = []
    baseline = {
        "score": sign * 100,
        "metrics": {"cost": sign * 100, "effort": 10, "work": 25000},
    }
    for i, score in enumerate(
        [
            101,
            101,
            98,
            97,
            None,
            98,
            96,
            96,
            None,
            99,
            94,
            96,
            97,
            None,
            94,
            101,
            102,
            95,
        ],
        1,
    ):
        db.observe_history(baseline, events, i)
        parent, island = db.select(i)
        lineage = db.lineage()
        program, references = db.sample_from_island(island - 1)
        assert parent == program.id.split(":")[0]
        assert references == [p for _, p in db.references]
        assert len(references) <= 4
        assert len({p.code for p in references} | {program.code}) == len(references) + 1
        assert db.select(i) == (parent, island)
        assert db.lineage() == lineage
        evaluation = (
            {
                "valid": True,
                "score": sign * score,
                "metrics": {
                    "cost": sign * score,
                    "effort": 2 ** (i % 4),
                    "work": 10 ** (i % 5),
                },
            }
            if score is not None
            else {"valid": False, "score": sign * -900}
        )
        best, elites = db.apply(
            i,
            "def solve(x): "
            + ("return x" if i % 2 else "return sum(range(x))")
            + f" + {i}",
            evaluation,
            features={"early": i % 4 / 4, "effort": i % 3 / 3} if full else None,
        )
        assert all(
            key.split(":")[0] not in {"P05", "P09", "P14"} for key in db.programs
        )
        events.append({"id": f"P{i:02d}", "evaluation": evaluation})
        rows.append(
            {
                "parent": parent,
                "island": island,
                "lineage": lineage,
                "refs": [p.id for p in references],
                "roles": [role for role, _ in db.references],
                "best": best,
                "elites": elites,
            }
        )
    return rows


@pytest.mark.parametrize("mode", ["native", "adaptive"])
@pytest.mark.parametrize("direction,full", [("min", True), ("max", False)])
def test_sampling_replays_across_processes(mode, direction, full):
    traces = [
        subprocess.check_output(
            [
                sys.executable,
                "-c",
                "import runpy, sys; runpy.run_path(sys.argv.pop(1), run_name='__main__')",
                __file__,
                mode,
                direction,
                str(full),
            ],
            env={"PYTHONHASHSEED": seed},
            text=True,
        )
        for seed in ("12", "789")
    ]
    assert traces[0] == traces[1]
    rows = json.loads(traces[0])
    assert rows[0]["parent"] == "P00" and rows[0]["refs"] == []
    assert rows[1]["island"] == 2
    assert rows[-1]["best"] == "P11"
    assert any(row["refs"] for row in rows)
    evidence = [row["lineage"]["selectionEvidence"] for row in rows]
    assert any(item["retainedMigrationsAfterPreviousAttempt"] for item in evidence)
    assert all(
        not evidence[i]["retainedMigrationsAfterPreviousAttempt"] for i in (5, 9, 14)
    )
    if mode == "adaptive":
        assert {item["arm"] for item in evidence} == {"native", "elite", "diverse"}
        assert any("crossIsland" in row["roles"] for row in rows)
        assert evidence[5]["priorOutcome"] == "failedOrDuplicate"
        assert evidence[5]["priorReward"] == -1
        assert all(item["behaviorAvailable"] is full for item in evidence)
        assert any(item["parentStructureFromBaseline"] > 0 for item in evidence)
        assert max(item["auxiliaryMetricCount"] for item in evidence) == (
            0 if full else 2
        )
        assert any(item["referenceComparableMetrics"] for item in evidence) is not full
    else:
        assert all(set(row["roles"]) <= {"native"} for row in rows)


def test_failed_requests_change_credit_based_selection_given_the_same_population():
    search = _search("adaptive", "max", None, migrationRate=0)
    choices = []
    for valid in (True, False):
        db = deepcopy(search)
        arms = []
        for i in range(1, 11):
            db.select(i)
            arm = db.lineage()["selectionEvidence"]["arm"]
            if arm == "elite" or valid:
                # Feed the outcome separately here so we can hold the legal
                # population fixed and isolate the effect of outcome credit.
                db.adaptive.record(db.parent.metrics["combined_score"])
            arms.append(arm)
        choices.append(arms)
    assert choices[1].count("native") < choices[0].count("native")


def test_adaptive_structure_changes_the_map_cell_without_using_fitness():
    db = _search("adaptive", "max", {"early": 0.2, "effort": 0.6}, islands=1)
    code = (
        "def solve(x):\n    for item in x:\n        if item:\n            return item"
    )
    db.select(1)
    evaluation = {"valid": True, "score": -100}
    db.apply(1, code, evaluation, features={"early": 0.2, "effort": 0.6})
    assert db.programs["P00"].metrics[STRUCTURAL_FEATURE] == 0.0
    assert db.programs["P01"].metrics[STRUCTURAL_FEATURE] > 0.1
    assert db.island_feature_maps[0]["2-6-0"] == "P00"
    assert "P01" in db.island_feature_maps[0].values()


def test_plain_project_reference_uses_aux_metrics_at_equal_primary_score_and_structure():
    db = _search("adaptive", "min", None, islands=1, migrationRate=0)

    def evaluation(work, setup):
        return {
            "valid": True,
            "score": 100,
            "metrics": {"scoreAlias": 100, "work": work, "setup": setup},
        }

    events = []
    baseline = evaluation(10, 50000)
    for i, result in enumerate(
        [baseline, evaluation(12, 60000), evaluation(100, 500000)], 1
    ):
        db.observe_history(baseline, events, i)
        db.select(i)
        db.apply(i, f"def solve(x): return x + {i}", result)
        events.append({"id": f"P{i:02d}", "evaluation": result})
    db.observe_history(
        baseline,
        events
        + [
            {"id": "P04", "evaluation": evaluation(987654321, 0)},
            {
                "id": "P01",
                "evaluation": {"valid": False, "metrics": {"scoreAlias": 999}},
            },
        ],
        4,
    )
    # Isolate the diversity reference slot: no local alternatives, all
    # candidates remain in the qualified global MAP population.
    db.islands[0] = {"P00"}
    db.adaptive._snapshot(db)
    parent = db.programs["P00"]
    without_metrics = deepcopy(db)
    without_metrics.adaptive.observe_history({"score": 100, "metrics": {}}, [], 4)
    assert (
        dict(without_metrics.adaptive.references(without_metrics, 0, parent))[
            "behavior"
        ].id
        == "P02"
    )
    assert dict(db.adaptive.references(db, 0, parent))["behavior"].id == "P03"
    assert db.adaptive.metric_keys == ("setup", "work")
    assert "P04" not in db.adaptive.metrics


@pytest.mark.parametrize("settings", [(100, 0), (0, 100), (0, 0)])
def test_native_calls_upstream_with_stock_sampling_rules_and_no_global_mutation(
    settings, monkeypatch
):
    db = _search(
        "native",
        "max",
        None,
        islands=2,
        migrationRate=0,
        exploration=settings[0],
        exploitation=settings[1],
    )
    original_code = ProgramDatabase.sample_from_island.__code__
    for i in range(1, 7):
        db.select(i)
        db.apply(i, f"return {i}", {"valid": True, "score": i})
    features = deepcopy(db.feature_stats)
    bests = db.island_best_programs.copy()
    rng_state = random.getstate()
    frames = []
    previous_profiler = sys.getprofile()
    try:
        sys.setprofile(
            lambda frame, event, _: (
                frames.append(frame.f_code) if event == "call" else None
            )
        )
        parent, refs = native_sample(db, 0)
    finally:
        sys.setprofile(previous_profiler)
    assert original_code in frames
    assert features == db.feature_stats
    assert bests == db.island_best_programs
    assert rng_state == random.getstate()

    # Run stock sampling under identical ordering and RNG in the test's isolated
    # scope. The production adapter never replaces the module binding.
    stock = _sampling_view(db, Random(0))
    for name in tuple(vars(stock)):
        if hasattr(getattr(stock, name), "__func__"):
            delattr(stock, name)
    monkeypatch.setitem(
        ProgramDatabase.sample_from_island.__globals__,
        "random",
        Random(f"native:{db.seed}:{db.attempt}"),
    )
    expected_parent, expected_refs = ProgramDatabase.sample_from_island(stock, 0, 4)
    assert parent is expected_parent
    assert [p for _, p in refs] == expected_refs[:4]


@pytest.mark.parametrize("mode", ["native", "adaptive"])
@pytest.mark.skipif(sys.platform != "darwin", reason="macOS project runner required")
def test_ordinary_controller_receives_the_same_granted_references(
    app, tmp_path, monkeypatch, mode
):
    from test_project_search import TASK, configured

    from algo_rsi.projects.continuous_control import NativeJournal

    # Capture what the stock controller actually submits. The adaptive fixture
    # also simulates a duplicate in other tests. Use seven distinct valid edits
    # here so both modes reach the exact same valid-iteration boundary.
    cli = tmp_path / "fake"
    cli.write_text(cli.read_text().replace("if i==3:", "if i==-1:"))
    submitted = {}
    original = NativeJournal.submit

    def capture(journal, function, *args):
        i, snapshot, parent, references = args
        submitted[f"P{i:02d}"] = (parent, snapshot["sampling_island"] + 1, references)
        return original(journal, function, *args)

    monkeypatch.setattr(NativeJournal, "submit", capture)
    files = TASK | {
        "score.py": TASK["score.py"].replace(
            '"cost":score',
            '"cost":score, "local_aux_only":score * 77 if data["x"] == 3 else -987654321',
        ),
    }
    meta = app.write("/api/projects/inspect", {"files": files})
    plan = app.write(
        "/api/projects/plan",
        {
            "snapshot": meta["snapshot"],
            "trusted": True,
            "config": configured(meta),
            "strategy": PRESETS["standard"]
            | {
                "searchMode": mode,
                "qualitySearch": True,
                "iterations": 7,
                "migrationInterval": 1,
            },
            "limit": 8,
        },
    )
    run = app.write(
        "/api/projects/start",
        {
            "ticket": plan["ticket"],
            "confirm": plan["token"],
            "consent": True,
            "confirmLimit": 8,
        },
    )
    app.projects.worker.join(timeout=20)
    folder = app.projects.folder(run["id"])
    record = history.load(folder)
    assert record["status"] == "completed"
    assert record["stopReason"] == "iterations"
    assert (tmp_path / "P01.stdin").read_text() == plan["promptPreview"]
    assert len(submitted) == len(record["events"]) == 8
    assert record["events"][0]["verdict"] == "invalid_response"
    assert any(event["referenceIds"] for event in record["events"])
    assert (
        sum(bool((e.get("evaluation") or {}).get("valid")) for e in record["events"])
        == 7
    )
    for event in record["events"]:
        label = event["id"]
        prompt = (tmp_path / f"{label}.stdin").read_text()
        wire = json.loads(prompt.splitlines()[-1])
        evidence = event["selectionEvidence"]
        assert submitted[label] == (
            evidence["parentCopy"],
            event["island"],
            evidence["sampledIds"],
        )
        assert event["parent"] == evidence["parentCopy"].split(":")[0]
        policy = wire["qualitySearch"]
        if policy.get("explorationType") == "independent":
            assert "references" not in policy and "parent" not in wire
            refs = []
        else:
            refs = [ref["id"] for ref in policy["references"]]
            assert refs == [item.split(":")[0] for item in evidence["sampledIds"]]
        assert event["referenceIds"] == refs
        assert "P01" not in refs and event["parent"] != "P01"
        assert not any(
            hidden in prompt
            for hidden in (
                "private developer",
                "private holdout",
                "score.py",
                "local_aux_only",
                "-987654321",
            )
        )
    assert search.verify(folder) == {"verified": True}


if __name__ == "__main__":
    print(
        json.dumps(
            _trace(sys.argv[1], sys.argv[2], sys.argv[3] == "True"), sort_keys=True
        )
    )
