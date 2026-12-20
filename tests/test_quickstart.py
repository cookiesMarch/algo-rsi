import json
from pathlib import Path

import pytest

from algo_rsi.experiment.records import digest
from algo_rsi.projects import quickstart, scope
from algo_rsi.server import Problem, Workspace

EXAMPLES = Path(__file__).resolve().parents[1] / "examples"


@pytest.mark.parametrize(
    ("folder", "original", "budget", "seconds", "limit"),
    [
        ("circle-packing", "try-circle", "circle", 2700, 60),
        ("vrptw", "gh1000-e", "vrptw", 1200, 40),
    ],
)
def test_checked_in_quickstart_matches_original_project_and_budget(
    folder, original, budget, seconds, limit, tmp_path
):
    package = scope.directory(EXAMPLES / "quickstart" / folder)
    upstream = scope.directory(EXAMPLES / original)
    raw_budget = (EXAMPLES / "budgets" / (budget + ".json")).read_bytes().decode()
    assert package == upstream | {quickstart.BUDGET_FILE: raw_budget}
    project, settings = quickstart.unwrap(package)
    assert project == upstream
    assert settings == json.loads(raw_budget)
    assert settings["strategy"]["seconds"] == seconds
    assert settings["limit"] == limit
    assert "iterations" not in settings["strategy"]
    assert quickstart.unwrap(upstream) == (upstream, None)
    assert quickstart.BUDGET_FILE in package

    app = Workspace(tmp_path / "repo", tmp_path / "data", None)
    try:
        meta = app.write("/api/projects/inspect", {"files": package})
        assert meta["quickstart"] == settings
        if folder == "circle-packing":
            assert meta["config"]["title"] == "circle packing"
            assert meta["config"]["description"].endswith("两两不重叠，允许相切。")
            assert "禁止硬编码解" not in meta["config"]["description"]
            assert meta["fixedSeconds"] == 200
            assert "允许相切" in meta["business"]["constraints"]
            assert "仅可用 Python 标准库和 NumPy" in meta["business"]["restrictions"]
        assert meta["snapshot"] == digest(upstream)
        assert meta["designerLocal"] is True
        assert app.projects.snapshot == (meta["snapshot"], upstream)
        assert quickstart.BUDGET_FILE not in meta["files"]
        legacy = app.write("/api/projects/inspect", {"files": upstream})
        assert "quickstart" not in legacy
        assert legacy["config"] == meta["config"]
        assert legacy["fixedSeconds"] == meta["fixedSeconds"]
    finally:
        app.close()


def test_scene_budget_is_editable_and_cannot_replace_project_contents():
    circle = scope.directory(EXAMPLES / "quickstart" / "circle-packing")
    vrptw = scope.directory(EXAMPLES / "quickstart" / "vrptw")
    for files in (
        circle | {"solver.py": circle["solver.py"] + "\n# edit\n"},
        circle | {quickstart.BUDGET_FILE: vrptw[quickstart.BUDGET_FILE]},
        circle | {quickstart.BUDGET_FILE: circle[quickstart.BUDGET_FILE] + " "},
        {name: content for name, content in circle.items() if name != "dev.json"},
        vrptw | {"extra.txt": "extra"},
    ):
        project, preset = quickstart.unwrap(files)
        assert preset == json.loads(files[quickstart.BUDGET_FILE])
        assert project == {
            name: content
            for name, content in files.items()
            if name != quickstart.BUDGET_FILE
        }
    budget = {
        "limit": 5,
        "strategy": {
            "seconds": 0,
            "patience": 0,
            "target": None,
            "qualitySearch": False,
            "migrationRate": 0,
        },
    }
    project, preset = quickstart.unwrap(
        circle | {quickstart.BUDGET_FILE: json.dumps(budget)}
    )
    assert preset == budget
    assert digest(project) == digest(scope.directory(EXAMPLES / "try-circle"))


def test_ordinary_import_preserves_partial_budget_and_reports_conflicts(tmp_path):
    project = {
        "solver.py": "def solve(case): return 0",
        "dev.json": '[{"x": 1}]',
    }
    app = Workspace(tmp_path / "repo", tmp_path / "data", None)
    try:
        budget = {"strategy": {"seconds": 0, "target": None, "qualitySearch": False}}
        result = app.write(
            "/api/projects/inspect",
            {
                "files": project | {quickstart.BUDGET_FILE: json.dumps(budget)},
            },
        )
        assert result["quickstart"] == budget
        assert result["snapshot"] == digest(project)
        assert not result["fixedRules"]
        for invalid, field in (
            ({"limit": 1001}, "limit"),
            ({"strategy": {"seconds": -1}}, "seconds"),
            (
                {"strategy": {"qualitySearch": False, "searchMode": "adaptive"}},
                "searchMode",
            ),
            ({"strategy": {"population": 3, "islands": 4}}, "population"),
        ):
            with pytest.raises(Problem, match=rf"rsi-budget.json.*{field}"):
                app.write(
                    "/api/projects/inspect",
                    {
                        "files": project
                        | {quickstart.BUDGET_FILE: json.dumps(invalid)},
                    },
                )
    finally:
        app.close()
