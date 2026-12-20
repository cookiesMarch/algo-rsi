from copy import deepcopy
from threading import Barrier

import pytest

from algo_rsi.projects import gh_b, gh_native, scope


@pytest.fixture
def project():
    files = scope.directory(gh_b.ROOT)
    return files, scope.manifest(files)


def test_frozen_reference_and_official_routes_replay_without_execution(
    project, monkeypatch
):
    files, cfg = project

    def forbidden(*_):
        raise AssertionError("solver invoked during frozen baseline replay")

    monkeypatch.setattr(gh_native, "solve", forbidden)
    result = gh_b.baseline(files, cfg)
    assert result["score"] == 0
    assert result["direction"] == "max"
    assert len(result["artifacts"]["instances"]) == 6
    assert all(
        row["elapsed_ns"] <= 5_000_000_000 for row in result["artifacts"]["instances"]
    )
    assert result["artifacts"]["instances"][0]["distance"] == 41828.3
    assert gh_b.replay(files, cfg, result) == result

    result["artifacts"]["instances"][0]["routes"][0][0] = 0
    with pytest.raises(ValueError, match="基线回执不符"):
        gh_b.replay(files, cfg, result)


def test_registration_only_permits_exact_frozen_tree_and_selected_edits(project):
    files, cfg = project
    key = "policy.py#block:restart"
    child = scope.apply(files, cfg, {key: "    return False\n"})
    assert gh_b.matches(files, cfg)
    assert gh_b.matches(child, cfg)
    assert gh_b.matches(child, cfg | {"solverSeconds": 5})
    assert not gh_b.matches(child, cfg | {"solverSeconds": 3})
    assert not gh_b.matches(child, cfg | {"searchGuards": {}})
    assert not gh_b.matches(child, cfg | {"description": "private material"})
    assert not gh_b.matches(child, cfg | {"title": "changed title"})
    assert not gh_b.matches(child | {"test.json": "[]"}, cfg)
    assert not gh_b.matches(child | {"extra.py": ""}, cfg)
    assert not gh_b.matches(
        child | {"policy.py": "# unapproved\n" + child["policy.py"]}, cfg
    )
    with pytest.raises(ValueError, match="原版开始"):
        gh_b.baseline(child, cfg)


def test_measure_dispatches_six_development_cases_and_replay_does_not_solve(
    project, monkeypatch
):
    files, cfg = project
    expected = {
        row["name"]: row["observation"] | {"routes": row["routes"]}
        for row in gh_b.baseline(files, cfg)["artifacts"]["instances"]
    }
    barrier = Barrier(6, timeout=5)
    observed = set()
    key = "policy.py#block:restart"
    child = scope.apply(files, cfg, {key: "    return False\n"})
    staged = {k: v for k, v in child.items() if k.endswith(".py") or k == "dev.json"}

    def fake_solve(case, source, *, deadline):
        assert deadline == 10
        assert source == child["policy.py"]
        observed.add(case["name"])
        barrier.wait()
        return expected[case["name"]]

    monkeypatch.setattr(gh_native, "solve", fake_solve)
    clock = iter([0] * 7 + [6])
    monkeypatch.setattr(gh_b, "monotonic", lambda: next(clock))
    result = gh_b.measure(staged, cfg, deadline=10)
    assert observed == expected.keys()
    assert result["valid"] and result["score"] == 0
    assert gh_b.replay(child, cfg, result) == result
    assert gh_b.feedback(result) == {
        "phase": "full",
        "status": "passed",
        "assessed": 6,
        "errors": [],
        "vehicles": [row["vehicles"] for row in result["artifacts"]["instances"]],
        "distance": [row["distance"] for row in result["artifacts"]["instances"]],
    }

    result["artifacts"]["instances"][0]["routes"] = []
    with pytest.raises(ValueError, match="逐例复核"):
        gh_b.replay(child, cfg, result)


def test_relative_weighting_and_per_case_vehicle_guard(project):
    files, cfg = project
    base = gh_b.baseline(files, cfg)
    original = base["artifacts"]["instances"]
    rows = deepcopy(original)
    rows[0]["distance"] *= 0.95
    rows[1]["distance"] *= 1.08
    result = gh_b._result(rows, 5.1, base)
    assert result["valid"] and result["score"] == pytest.approx(-0.5)

    rows[0]["distance"] *= 0.8
    rows[0]["vehicles"] += 1
    rows[1]["vehicles"] -= 1
    rejected = gh_b._result(rows, 5.1, base)
    assert rejected["metrics"]["vehicles"] == base["metrics"]["vehicles"]
    assert rejected["searchGuard"]["observedScore"] > 0
    assert rejected["searchGuard"]["failures"][0]["instance"] == rows[0]["name"]
    assert rejected["artifacts"]["stages"][0]["status"] == "guard"
    assert not rejected["valid"] and rejected["score"] is None


def test_empty_solution_is_invalid_and_replayed(project):
    files, cfg = project
    case = gh_b._cases(files, cfg)[0]
    row = gh_b._row(
        case,
        {
            "routes": [],
            "trace": [],
            "elapsed_ns": 5_002_000_000,
            "iterations": 1,
            "seed": 42,
            "fixed_iterations": None,
        },
    )
    assert not row["valid"]
    assert "没有限时可行解" in row["feedback"]
    assert gh_b._replay_row(case, row) == row


def test_runner_unavailability_is_fatal(project, monkeypatch):
    files, cfg = project

    def unavailable(*_):
        raise gh_native.RunnerUnavailable("sandbox blocked")

    monkeypatch.setattr(gh_native, "solve", unavailable)
    with pytest.raises(gh_native.RunnerUnavailable, match="sandbox blocked"):
        gh_b.measure(files, cfg)


def test_frozen_paired_review_and_offline_replay_with_surrogate_cases(
    project, monkeypatch
):
    files, cfg = project
    cases = gh_b._cases(files, cfg)
    measured = {
        row["name"]: row for row in gh_b.baseline(files, cfg)["artifacts"]["instances"]
    }
    child = scope.apply(files, cfg, {"policy.py#block:restart": "    return False\n"})
    sources = []

    def fake_cases(_files, _cfg, *, test):
        assert test
        return cases

    def fake_run(case, source, deadline):
        assert deadline is None
        sources.append(source)
        return measured[case["name"]]

    # Never open or solve the actual holdout in this test.
    monkeypatch.setattr(gh_b, "_cases", fake_cases)
    monkeypatch.setattr(gh_b, "_run", fake_run)
    clock = iter((0, 6, 0, 6))
    monkeypatch.setattr(gh_b, "monotonic", lambda: next(clock))
    result = gh_b.assess(files, cfg, child)
    assert sources == [None] * 6 + [child["policy.py"]] * 6
    assert result["candidate"]["score"] == result["baseline"]["score"] == 0
    assert not result["passed"]
    assert "未严格改善" in result["reason"]
    assert gh_b.assess(files, cfg, child, saved=result) == result
    assert len(sources) == 12


def test_unrelated_project_needs_no_bundled_study(monkeypatch):
    def missing():
        raise FileNotFoundError("GH1000 assets are not present")

    monkeypatch.setattr(gh_b, "_reference", missing)
    assert not gh_b.matches(
        {"policy.py": "", "judge.py": "custom judge"},
        {
            "direction": "max",
            "entry": "solver.py:solve",
            "evaluator": "judge.py:evaluate",
        },
    )
