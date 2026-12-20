"""Scenario contracts shared by the registered baseline and reviewed candidates."""

import json
import subprocess
import sys
from pathlib import Path

import pytest

from vrptw import adapter
from vrptw.solver import solve


def test_plan_catches_missing_return_check_and_rejects_ambiguous_goals():
    good = adapter.plan("准时送完，先少用车，再少跑路")
    assert good["valid"] and not good["errors"]
    assert len(good["probes"]) == 10 and all(p["passed"] for p in good["probes"])
    assert [m["key"] for m in good["metrics"]] == ["vehicles", "distance"]
    assert len(good["constraints"]) == 4
    assert good["budget"]["rounds"] == 20 and good["budget"]["remove"] == 7
    bad = adapter.plan(adapter.GOAL, check_depot=False)
    assert not bad["valid"]
    assert [p["name"] for p in bad["probes"] if not p["passed"]] == ["回仓超时"]
    assert "回仓超时" in " ".join(bad["errors"])
    assert not adapter.plan("先少跑路，再少用车")["valid"]
    assert not adapter.plan(adapter.GOAL + "，可以漏送")["valid"]


def test_valid_first_then_vehicles_then_distance_with_tolerance():
    base = {"valid": True, "vehicles": 4, "distance": 300}
    assert adapter.compare(dict(base, vehicles=5, distance=240), base) > 0
    assert adapter.compare(dict(base, distance=299), base) < 0
    assert adapter.compare(dict(base, distance=300 - 5e-8), base) == 0
    assert (
        adapter.compare({"valid": False, "vehicles": None, "distance": None}, base) > 0
    )


def test_new_process_repeats_every_choice_and_raw_route_in_order():
    seeds = adapter.DEV_SEEDS
    first = adapter.evaluate(seeds)
    raw = subprocess.check_output(
        [sys.executable, "-B", "-m", "vrptw"],
        input=json.dumps({"seeds": seeds}),
        text=True,
    )
    repeated = json.loads(raw)
    assert repeated == first
    assert repeated["valid"]
    assert adapter.first_change(first, repeated) is None
    assert [case["seed"] for case in repeated["cases"]] == list(seeds)
    for case in repeated["cases"]:
        assert case["solverSeed"] == case["seed"] + 111
        assert len(case["instance"]["customers"]) == 25
        assert 0 < case["calls"] <= 20 * 28
        assert [(t["round"], t["step"]) for t in case["trace"]] == [
            (i, j) for i in range(1, 21) for j in range(1, 8)
        ]
    repeated["cases"][1]["trace"][9]["customer"] = 99
    delta = adapter.first_change(first, repeated)
    assert delta["id"] == "dev-02"
    assert (delta["round"], delta["step"]) == (2, 3)
    assert delta["after"]["customer"] == 99


def test_no_alternative_skips_priority_and_preserves_pending_order():
    # Capacity forces singletons. Equal windows and coordinates keep pending order.
    nodes = [
        {
            "id": i,
            "x": 0,
            "y": 0,
            "demand": int(i != 0),
            "ready": 0,
            "due": 30,
            "service": 0,
        }
        for i in range(4)
    ]
    run = solve({"customers": nodes, "capacity": 1}, 123)
    assert run["routes"] == [[1], [2], [3]]
    assert run["calls"] == 0
    assert [t["customer"] for t in run["trace"]] == [1, 2, 3] * 20
    assert all(t["priority"] is None and t["second"] is None for t in run["trace"])


@pytest.mark.parametrize("seeds", [[], [True], [3, 3], [-1], [2**32], ["7"]])
def test_evaluation_declines_invalid_or_repeated_seeds(seeds):
    with pytest.raises(ValueError):
        adapter.evaluate(seeds)


def test_project_adapter_locates_unique_source_and_rejects_drift():
    files = {p.as_posix(): p.read_text() for p in Path("vrptw").glob("*.py")}
    result = adapter.locate(files)
    assert result["path"] == "vrptw/priority.py" and result["symbol"] == "priority"
    assert result["source"] == files[result["path"]]
    assert result["inputs"] == {
        "cost": "float",
        "second": "float",
        "demand": "int",
        "due": "int",
    }
    assert result["caller"]["path"] == "vrptw/solver.py"
    for text in [
        "",
        result["source"] * 2,
        result["source"].replace("due: int", "due: str"),
        result["source"] + "print(1)\n",
        result["source"] + "# " + "x" * 5000,
    ]:
        with pytest.raises(ValueError):
            adapter.locate({**files, result["path"]: text})
    with pytest.raises(ValueError):
        adapter.locate({**files, "vrptw/solver.py": "pass"})


def test_judge_rejects_corrupt_instance_or_route_without_reporting_zero_score():
    sample = adapter.plan(adapter.GOAL)["probes"][0]["instance"]
    depot, first, second = sample["customers"]
    for data, routes in [
        (dict(sample, capacity=float("nan")), [[1, 2]]),
        (
            dict(sample, customers=[depot, dict(first, due=float("nan")), second]),
            [[1, 2]],
        ),
        (dict(sample, customers=[depot, None, second]), [[1, 2]]),
        (dict(sample, customers=[depot, second, first]), [[1, 2]]),
        (sample, [[True, 2]]),
        (sample, [[1, 2.0]]),
        (sample, None),
    ]:
        judgment = adapter.score(data, routes)
        assert not judgment["valid"] and judgment["errors"]
        assert judgment["vehicles"] is None and judgment["distance"] is None


@pytest.mark.parametrize(
    ("before", "after"),
    [
        ("from .priority import priority", "from builtins import max as priority"),
        ("ROUNDS = 20", "priority = max\nROUNDS = 20"),
        ("value = priority", "priority = min\n        value = priority"),
    ],
)
def test_rejects_rebound_caller(before, after):
    caller = "vrptw/solver.py"
    source = Path(caller).read_text()
    assert before in source
    with pytest.raises(ValueError):
        adapter.locate(
            {
                caller: source.replace(before, after),
                "vrptw/priority.py": Path("vrptw/priority.py").read_text(),
            }
        )


def test_project_checks_tracked_runtime_inputs_but_ignores_other_paths(tmp_path):
    def git(*args):
        subprocess.run(["git", *args], cwd=tmp_path, check=True, capture_output=True)

    # A local fixture also works in an exported tree or while the first merge is staged.
    git("init", "-q")
    for name in (
        "vrptw/solver.py",
        "vrptw/priority.py",
        "tests/test_baseline.py",
        ".python-version",
        "uv.lock",
        "pyproject.toml",
        "AGENTS.md",
    ):
        path = tmp_path / name
        path.parent.mkdir(exist_ok=True)
        path.write_bytes(Path(name).read_bytes())
    (tmp_path / "scripts").mkdir()
    (tmp_path / "scripts/check.sh").write_text("test -s vrptw/priority.py\n")
    git("add", ".")
    git(
        "-c",
        "user.name=Fixture",
        "-c",
        "user.email=test@example.invalid",
        "commit",
        "-qm",
        "registered project",
    )
    (tmp_path / "AGENTS.md").write_text("unrelated documentation change")
    assert adapter.project(tmp_path)["target"]["symbol"] == "priority"
    for name in (".python-version", "uv.lock", "pyproject.toml", "scripts/check.sh"):
        path = tmp_path / name
        original = path.read_bytes()
        path.write_bytes(original + b"\n")
        with pytest.raises(ValueError, match="未提交"):
            adapter.project(tmp_path)
        path.write_bytes(original)
    assert adapter.project(tmp_path)["target"]["symbol"] == "priority"
