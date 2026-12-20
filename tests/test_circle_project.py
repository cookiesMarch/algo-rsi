"""Circle packing project contract and strict geometry regressions."""

import importlib.util
import json
import math
from decimal import Decimal
from pathlib import Path

import pytest

from algo_rsi.projects import intake, runner, scope, selftest

PROJECT = Path(__file__).resolve().parents[1] / "examples/projects/circle"
SPEC = importlib.util.spec_from_file_location("circle_judge", PROJECT / "judge.py")
judge = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(judge)


@pytest.fixture
def packing():
    return json.loads((PROJECT / "rsi-checks.json").read_text())[0]["outputs"][0]


def test_tangent_packing_scores_from_returned_radii(packing):
    expected = float(
        100 * (Decimal("2.635983084919") - Decimal("1.625")) / Decimal("2.635983084919")
    )

    def solve(payload):
        assert payload == {"n": 26}
        return packing

    result = runner._result(judge.evaluate(solve, {"n": 26}), "max")
    assert result["valid"] is True
    assert result["score"] == 1.625
    assert result["metrics"] == {
        "radiusSum": 1.625,
        "bks": 2.635983084919,
        "signedGapPct": expected,
    }
    assert result["feedback"] == "26 个圆均可行，半径总和 1.625。"
    assert result["artifacts"]["circles"] == packing
    assert result["artifacts"]["feasibility"]["passed"] is True


@pytest.mark.parametrize(
    ("row", "message"),
    [
        ([True, 0.5, 0.01], "布尔"),
        ([0.5, 0.5, True], "布尔"),
        ([0.5, 0.5, math.nan], "有限"),
        ([math.inf, 0.5, 0.01], "有限"),
        ([0.5, 0.5, -math.inf], "有限"),
        ([0.5, 0.5, 0], "有限"),
        ([0.5, 0.5, -0.01], "有限"),
        ([10**300, 0.5, 0.01], "单位正方形"),
        ([0.5, 0.5, "0.01"], "数值"),
        ([0.5, 0.5], "必须为"),
        ({"x": 0.5, "y": 0.5, "r": 0.01}, "必须为"),
    ],
)
def test_rejects_invalid_triples(packing, row, message):
    packing[-1] = row
    result = runner._result(judge.evaluate(lambda _: packing, {"n": 26}), "max")
    assert result["valid"] is False
    assert result["score"] is None
    assert message in result["feedback"]
    assert "circles" not in result["artifacts"]


def test_exact_geometry_rejects_rounding_hidden_violations(packing):
    # Addition rounds to 1.0, but the represented disk protrudes.
    radius = math.nextafter(1 / 16, math.inf)
    assert 15 / 16 + radius == 1
    outside = packing[:-1] + [[15 / 16, 0.5, radius]]
    assert "超出" in judge.evaluate(lambda _: outside, {"n": 26})["feedback"]

    packing[1][0] = math.nextafter(packing[1][0], packing[0][0])
    assert (
        "第 1 个圆与第 2 个圆重叠"
        in judge.evaluate(lambda _: packing, {"n": 26})["feedback"]
    )


def test_rounding_cannot_trigger_a_false_target_hit(monkeypatch, packing):
    from fractions import Fraction

    threshold = Fraction("1.62500000000000001")
    assert float(threshold) == 1.625
    monkeypatch.setattr(judge, "BKS", threshold)
    missed = judge.evaluate(lambda _: packing, {"n": 26})
    assert missed["score"] == missed["metrics"]["radiusSum"] == math.nextafter(1.625, 0)
    assert missed["metrics"]["signedGapPct"] == float(
        100 * (threshold - Fraction("1.625")) / threshold
    )

    monkeypatch.setattr(judge, "BKS", Fraction("1.625"))
    reached = judge.evaluate(lambda _: packing, {"n": 26})
    assert reached["score"] == reached["metrics"]["radiusSum"] == 1.625
    assert reached["metrics"]["signedGapPct"] == 0


def test_case_shape_and_count(packing):
    assert not judge.evaluate(lambda _: packing, {"n": True})["valid"]
    for output in ({"circles": packing}, packing[:-1], packing + packing[:1]):
        assert not judge.evaluate(lambda _, value=output: value, {"n": 26})["valid"]


def test_project_import_and_real_evaluator_selftests():
    files = scope.directory(PROJECT)
    meta = intake.inspect(files)
    config = meta["config"]
    assert not meta["intake"]["issues"]
    assert config["targets"] == ["solver.py#module"]
    assert config["test"] == ""
    assert config["evaluator"] == "judge.py:evaluate"
    assert list(scope.preview(files, config)) == ["solver.py#module"]
    checks = selftest.run(files, config, json.loads(files["rsi-checks.json"]))
    assert checks["status"] == "passed", checks
    assert [row["valid"] for row in checks["rows"]] == [True, False, False]


def test_random_greedy_baseline_runs_in_project_sandbox():
    files = scope.directory(PROJECT)
    config = intake.inspect(files)["config"]
    result = runner.evaluate(
        files,
        config["entry"],
        config["evaluator"],
        config["development"],
        config["direction"],
    )
    assert result["valid"], result["feedback"]
    assert result["metrics"]["radiusSum"] == pytest.approx(
        1.5766655250450543, rel=0, abs=1e-12
    )
    assert len(result["artifacts"]["circles"]) == 26
