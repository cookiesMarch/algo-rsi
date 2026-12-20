import json
import subprocess
import sys
from pathlib import Path

import pytest

from scheduling import adapter


def test_judge_recomputes_weighted_completion_and_rejects_bad_orders():
    data = {
        "jobs": [
            {"id": 1, "duration": 2, "weight": 1, "due": 1},
            {"id": 2, "duration": 3, "weight": 3, "due": 2},
        ]
    }
    # Due dates are hints. Completing at times 2 and 5 costs 2 + 3*5.
    assert adapter.score(data, [1, 2])["weightedCompletion"] == 17
    assert adapter.score(data, [2, 1])["weightedCompletion"] == 14
    for order in ([], [1], [1, 1, 2], [1, 3], [True, 2], [1.0, 2], None):
        result = adapter.score(data, order)
        assert not result["valid"] and result["errors"]
        assert result["weightedCompletion"] is None
    data["jobs"][0]["duration"] = -1
    assert not adapter.score(data, [1, 2])["valid"]


def test_plan_disallows_changed_goal_and_detects_missing_job_check():
    plan = adapter.plan(adapter.GOAL)
    assert plan["valid"] and all(p["passed"] for p in plan["probes"])
    assert plan["budget"] == {"jobs": 12, "development": 6, "holdout": 12}
    assert [m["key"] for m in plan["metrics"]] == ["weightedCompletion"]
    assert not adapter.plan("最小化逾期时间")["valid"]
    faulty = adapter.plan(adapter.GOAL, check_depot=False)
    assert not faulty["valid"] and "漏排" in faulty["errors"][0]
    assert [p["name"] for p in faulty["probes"] if not p["passed"]] == ["漏排作业"]


def run_cli(folder: Path, request: dict):
    return subprocess.run(
        [sys.executable, "-B", "-E", "-S", "-m", "scheduling"],
        input=json.dumps(request),
        check=False,
        cwd=folder,
        text=True,
        capture_output=True,
    )


def test_cli_repeats_development_and_accepts_only_seeds():
    first = adapter.evaluate(adapter.DEV_SEEDS)
    assert first["valid"] and first["calls"] == 72
    assert [c["id"] for c in first["cases"]] == [f"dev-0{i}" for i in range(1, 7)]
    assert json.loads(run_cli(Path.cwd(), {"seeds": adapter.DEV_SEEDS}).stdout) == first
    assert run_cli(Path.cwd(), {"seeds": [1], "source": "pass"}).returncode
    assert adapter.evaluate([2**32 - 1])["cases"][0]["solverSeed"] == 110


@pytest.mark.parametrize("seeds", [[True], [], [-1], [2**32], [1, 1], [2.0]])
def test_invalid_seeds(seeds):
    with pytest.raises(ValueError):
        adapter.evaluate(seeds)


def run_rules(tmp_path, seeds, **options):
    # Explicit snippets, even when this suite runs inside an edited trial tree.
    folder = tmp_path / "scheduling"
    folder.mkdir()
    for source in Path("scheduling").glob("*.py"):
        (folder / source.name).write_bytes(source.read_bytes())
    results = []
    for expr in ["duration", "duration * (4 - weight)", "0 - duration"]:
        (folder / "priority.py").write_text(f"{adapter.SIGNATURE}\n    return {expr}\n")
        run = run_cli(tmp_path, {"seeds": seeds, **options})
        assert run.returncode == 0, run.stderr
        results.append(json.loads(run.stdout))
    return results


def test_engineering_proposals_change_actual_order_and_cost(tmp_path):
    base, better, worse = run_rules(tmp_path, adapter.DEV_SEEDS)
    assert adapter.compare(better, base) < 0 < adapter.compare(worse, base)
    assert adapter.compare(base, base) == 0
    assert adapter.compare({"valid": False}, worse) > 0
    assert adapter.first_change(base, base) is None
    change = adapter.first_change(base, better)
    assert change["before"]["job"] != change["after"]["job"]
    rule, bad_rule = adapter.FIXTURE_RULES
    assert adapter.feedback_for("P01", rule, base, better)["reason"] == "improved"
    feedback = adapter.feedback_for("P02", bad_rule, better, worse)
    assert feedback["reason"] == "higher_cost"
    assert feedback["totals"]["weightedCompletion"] == [
        better["weightedCompletion"],
        worse["weightedCompletion"],
    ]
    assert feedback["weightedCompletion"][1] > feedback["weightedCompletion"][0]
    worse["cases"][-1]["solverSeed"] += 1
    with pytest.raises(ValueError):
        adapter.feedback_for("P02", bad_rule, better, worse)


def test_reassessment_pairs_fresh_cases_and_rejects_any_regression(tmp_path):
    seeds = list(range(200, 212))
    base, better, worse = run_rules(tmp_path, seeds)
    success = {"exit": 0}
    decision = adapter.assess(base, better, seeds, success)
    assert decision["status"] == "eligible" and decision["holdout"]["losses"] == 0
    assert adapter.assess(base, base, seeds, success)["reason"] == "no_holdout_gain"
    assert (
        adapter.assess(base, better, seeds, {"exit": 1})["reason"]
        == "regression_failed"
    )
    with pytest.raises(ValueError):
        adapter.assess(base, dict(base, weightedCompletion=0), seeds, success)
    better["cases"][0] = worse["cases"][0]
    better["weightedCompletion"] = sum(c["weightedCompletion"] for c in better["cases"])
    assert adapter.compare(better, base) < 0
    assert adapter.assess(base, better, seeds, success)["reason"] == "cost_regression"
    with pytest.raises(ValueError):
        adapter.feedback_for("P01", "weight", base, better)
    for invalid in [
        seeds[::-1],
        seeds[:6],
        seeds[:11] + [seeds[0]],
        seeds[:11] + [adapter.DEV_SEEDS[0]],
    ]:
        with pytest.raises(ValueError):
            adapter.assess(base, better, invalid, success)
    better["cases"][1]["instance"]["jobs"][0]["duration"] += 1
    with pytest.raises(ValueError):
        adapter.assess(base, better, seeds, success)


def test_target_binds_one_real_call_and_declines_solver_or_source_drift():
    files = {p.as_posix(): p.read_text() for p in Path("scheduling").glob("*.py")}
    target = adapter.locate(files)
    assert target["source"] == files["scheduling/priority.py"]
    assert target["inputs"] == {"duration": "int", "weight": "int", "due": "int"}
    caller = target["caller"]
    assert caller["symbol"] == "solve"
    solver = files[caller["path"]]
    assert "priority(" in solver.splitlines()[caller["line"] - 1]
    with pytest.raises(ValueError):
        adapter.locate({**files, caller["path"]: solver.replace("priority(", "max(")})
    for text in [
        "",
        target["source"] + "print(1)\n",
        target["source"] * 2,
        target["source"].replace("weight: int", "weight: str"),
    ]:
        with pytest.raises(ValueError):
            adapter.locate({**files, adapter.TARGET: text})


def test_only_registered_clean_sources_are_exposed(tmp_path):
    def git(*args):
        subprocess.run(["git", *args], cwd=tmp_path, check=True, capture_output=True)

    git("init", "-q")
    (tmp_path / "tests").mkdir()
    (tmp_path / "tests/test_scheduling.py").write_bytes(Path(__file__).read_bytes())
    (tmp_path / "scheduling").mkdir()
    for source in Path("scheduling").glob("*.py"):
        (tmp_path / source).write_bytes(source.read_bytes())
    git("add", ".")
    git(
        "-c",
        "user.name=Fixture",
        "-c",
        "user.email=test@example.invalid",
        "commit",
        "-qm",
        "Registered fixture",
    )
    project = adapter.project(tmp_path)
    assert set(project["files"]) == {
        p.as_posix() for p in Path("scheduling").glob("*.py")
    }
    assert project["tests"] == ["tests/test_scheduling.py"]
    (tmp_path / "scheduling/judge.py").write_text("pass\n")
    with pytest.raises(ValueError):
        adapter.project(tmp_path)


def test_sample_files_are_equivalent_and_csv_groups_by_first_appearance():
    example = Path("docs/final-demo/scheduling.json").read_text()
    data = adapter.parse_dataset("json", example)
    assert data == json.loads(example) == adapter.validate_dataset(data)
    csv = Path("docs/final-demo/scheduling.csv").read_text()
    assert adapter.parse_dataset("csv", csv) == data
    header, a1, a2, b1, b2, b3 = csv.splitlines()
    mixed = "\ufeff" + f"{header}\r\n{a1}\r\n{b1}\r\n{a2}\r\n{b2}\r\n{b3}"
    assert adapter.parse_dataset("csv", mixed) == data


def test_data_limits_and_strict_types_are_checked_on_replay_too():
    job = {"id": 1, "duration": 1, "weight": 2, "due": 1}
    case = {"name": "早班 1", "jobs": [job]}
    largest = [
        dict(job, id=i, duration=1000, weight=100, due=1000000) for i in range(1, 51)
    ]
    data = [dict(case, name=str(i), jobs=largest) for i in range(6)]
    assert adapter.validate_dataset(data) == data
    for bad in (
        None,
        [],
        {},
        [case, case],
        data + [case],
        [dict(case, other=1)],
        [dict(case, name=" ")],
        [dict(case, name="<code>")],
        [dict(case, jobs=[])],
        [dict(case, jobs=largest + [job])],
        [dict(case, jobs=[job, job])],
    ):
        with pytest.raises(ValueError, match="[一-鿿]"):
            adapter.validate_dataset(bad)
    for wrong in (
        {"id": True},
        {"id": 2},
        {"extra": 1},
        {"weight": 0},
        {"duration": 1001},
        {"weight": 101},
        {"due": 1000001},
        {"duration": 1.0},
        {"due": "2"},
    ):
        with pytest.raises(ValueError, match="[一-鿿]"):
            adapter.validate_dataset([dict(case, jobs=[dict(job, **wrong)])])


def test_invalid_files_have_actionable_errors_and_cannot_overwrite_fields():
    for fmt, text in [
        (
            "json",
            '[{"name":"A","name":"B","jobs":[{"id":1,"duration":1,"weight":3,"due":8}]}]',
        ),
        ("json", "["),
        ("json", "[" * 1500),
        ("json", "[1" + "0" * 5000 + "]"),
        ("json", "\ud800"),
        ("json", " " * 65536 + "[]"),
        ("txt", "[]"),
        ("csv", ""),
        ("csv", "id,weight"),
        ("csv", 'name,id,duration,weight,due\n"A,1,1,1,1'),
        ("csv", "name,id,duration,weight,due\nA,1,1.0,1,1"),
        ("csv", "name,id,duration,weight,due\nA,1,2,3,4,5"),
        ("csv", "name,id,duration,weight,due\nA,1,1,1,1\nA,1,1,1,1"),
    ]:
        with pytest.raises(ValueError, match="[一-鿿]"):
            adapter.parse_dataset(fmt, text)


def test_uploaded_jobs_drive_cli_cost_and_only_development_feedback(tmp_path):
    data = adapter.parse_dataset(
        "csv", Path("docs/final-demo/scheduling.csv").read_text()
    )
    plan = adapter.plan(adapter.GOAL, dataset=data)
    assert plan["budget"] == {
        "totalJobs": 5,
        "jobsPerCase": [2, 3],
        "holdout": 12,
        "development": 2,
    }
    seeds = list(adapter.DEV_SEEDS[:2])
    assert plan["developmentSeeds"] == seeds
    request = {"dataset": data, "seeds": seeds}
    actual = adapter.evaluate(**request)
    assert actual["calls"] == 5
    assert [c["instance"] for c in actual["cases"]] == data
    assert json.loads(run_cli(Path.cwd(), request).stdout) == actual
    base, better, worse = run_rules(tmp_path, seeds, dataset=data)
    assert base["weightedCompletion"] == 51
    assert better["weightedCompletion"] == 42
    assert worse["weightedCompletion"] == 70
    changed = adapter.validate_dataset(data)
    changed[0]["jobs"][0]["duration"] += 1
    measured = adapter.evaluate(seeds, dataset=changed)
    assert measured["weightedCompletion"] != actual["weightedCompletion"]
    with pytest.raises(ValueError):
        adapter.feedback_for("P02", "duration", actual, measured)
    feedback = adapter.feedback_for("P01", adapter.FIXTURE_RULES[0], base, better)
    assert feedback["reason"] == "improved" and feedback["case"] == "dev-01"
    assert feedback["weightedCompletion"] == [17, 14]
    for bad in (
        {"seeds": [1, 2]},
        {"seeds": seeds[::-1]},
        {"dataset": data[:1]},
        {"dataset": None},
        {"dataset": []},
        {"source": "pass"},
    ):
        assert run_cli(Path.cwd(), dict(request, **bad)).returncode
    truncated = adapter.evaluate(seeds)
    with pytest.raises(ValueError):
        adapter.feedback_for("P02", "weight", truncated, truncated)
