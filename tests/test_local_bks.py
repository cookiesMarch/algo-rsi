"""Keep the optional display comparison independent of score and stop conditions."""

import json
from pathlib import Path

import pytest
from test_project_search import TASK, app, configured  # noqa: F401

from algo_rsi.custom.strategy import PRESETS
from algo_rsi.projects import history, local_bks, quickstart, scope
from algo_rsi.server import Problem

ROOT = Path(__file__).resolve().parents[1] / "examples" / "quickstart"


def test_bks_declaration_is_separate_from_the_local_stop_target(app):  # noqa: F811
    package = scope.directory(ROOT / "circle-packing")
    budget = json.loads(package[quickstart.BUDGET_FILE])
    budget["strategy"]["target"] = 9
    package[quickstart.BUDGET_FILE] = json.dumps(budget)
    info = app.write("/api/projects/inspect", {"files": package})
    assert info["localBks"] == {"source": "evaluator", "value": 2.635983084919}
    assert info["quickstart"]["strategy"]["target"] == 9
    assert info["fixedSeconds"] == 200
    budget["bks"] = 9
    package[quickstart.BUDGET_FILE] = json.dumps(budget)
    with pytest.raises(Problem, match="与评测器声明不同"):
        app.write("/api/projects/inspect", {"files": package})
    info = app.write(
        "/api/projects/inspect", {"files": scope.directory(ROOT / "vrptw")}
    )
    assert info["localBks"] is None


@pytest.mark.parametrize("value", [0, None, 98765.4321])
def test_reference_is_display_only_and_persists(app, value):  # noqa: F811
    files = TASK | {quickstart.BUDGET_FILE: json.dumps({"bks": -12345.67})}
    info = app.write("/api/projects/inspect", {"files": files})
    assert info["localBks"] == {"source": "project", "value": -12345.67}
    assert "bks" not in info["config"]
    plan = app.write(
        "/api/projects/plan",
        {
            "config": configured(info),
            "snapshot": info["snapshot"],
            "trusted": True,
            "limit": 2,
            "strategy": PRESETS["quick"] | {"target": 3, "qualitySearch": True},
            "bks": value,
        },
    )
    expected = {"source": "manual", "value": value} if value is not None else None
    assert plan["localBks"] == expected
    assert plan["baseline"]["score"] == 3
    assert "98765.4321" not in plan["promptPreview"]
    assert "-12345.67" not in plan["promptPreview"]
    # Baseline already meets the stop condition. This fixture never calls a model.
    run = app.write(
        "/api/projects/start",
        {"ticket": plan["ticket"], "confirm": plan["token"], "consent": True},
    )
    app.projects.worker.join(timeout=10)
    record = history.load(app.projects.folder(run["id"]))
    assert record["stopReason"] == "target" and not record["events"]
    assert "localBks" not in record
    assert app.read("/api/projects/run", {"id": [run["id"]]})["localBks"] == expected
    assert app.write("/api/projects/verify", run) == {"verified": True}
    assert (
        app.write("/api/projects/inspect", {"reuse": run["id"]})["localBks"] == expected
    )


def test_invalid_reference_is_not_a_number():
    for value in [True, "0", float("nan"), float("inf"), [], 2**54]:
        with pytest.raises(ValueError):
            local_bks.validate(value)
    assert local_bks.declared({"a.py": "BKS = unknown()"}, "a.py:fn") is None
