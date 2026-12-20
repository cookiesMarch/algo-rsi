import json
from pathlib import Path

import pytest

from algo_rsi.experiment.records import digest
from algo_rsi.projects import quickstart, scope
from algo_rsi.server import Workspace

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
    assert quickstart.unwrap(upstream) == (upstream, None)
    assert quickstart.BUDGET_FILE in package

    app = Workspace(tmp_path / "repo", tmp_path / "data", None)
    try:
        meta = app.write("/api/projects/inspect", {"files": package})
        assert meta["quickstart"] == settings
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


def test_quickstart_never_strips_budget_from_a_nonmatching_package():
    circle = scope.directory(EXAMPLES / "quickstart" / "circle-packing")
    vrptw = scope.directory(EXAMPLES / "quickstart" / "vrptw")
    for files in (
        circle | {"solver.py": circle["solver.py"] + "\n# edit\n"},
        circle | {quickstart.BUDGET_FILE: vrptw[quickstart.BUDGET_FILE]},
        circle | {quickstart.BUDGET_FILE: circle[quickstart.BUDGET_FILE] + " "},
        {name: content for name, content in circle.items() if name != "dev.json"},
        vrptw | {"extra.txt": "extra"},
    ):
        assert quickstart.unwrap(files) == (files, None)
