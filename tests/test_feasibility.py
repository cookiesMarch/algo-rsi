"""Exercise the real interpreter and check the boundary between clues and evidence."""

from pathlib import Path

import pytest

from algo_rsi import feasibility
from algo_rsi.custom import runtime, workspace
from algo_rsi.custom.strategy import PRESETS
from algo_rsi.projects import scope, search
from algo_rsi.server import Problem, Workspace


def example():
    sample = workspace.samples()["sample"]
    return sample, runtime.parse_data("csv", sample["text"])


def test_preflight_records_actual_guards_with_no_extra_evaluation(
    tmp_path, monkeypatch
):
    sample, _ = example()
    calls = []
    original = runtime._run

    def observe(source, kind, *args):
        calls.append(kind)
        return original(source, kind, *args)

    monkeypatch.setattr(runtime, "_run", observe)
    app = Workspace(tmp_path / "repo", tmp_path / "out", None)
    response = app.write("/api/custom/plan", sample)
    assert calls == ["algorithm", "evaluator"]
    assert response["baseline"]["score"] == 128
    proof = response["preflight"]["feasibility"]
    assert proof == response["baseline"]["artifacts"]["feasibility"]
    assert proof["status"] == "passed"
    assert [r["line"] for r in proof["rules"]] == [2, 4]
    assert proof["rows"] == [{"index": i, "passed": True} for i in range(1, 5)]
    assert app.uploads.pending[1]["inputs"]["evaluator"] == sample["evaluator"]
    with pytest.raises(Problem, match="已发现检查"):
        app.write("/api/custom/plan", sample | {"checkMode": "waived"})


@pytest.mark.parametrize(
    ("result", "error"),
    [("True", "排除 bool"), ("1.5", "整数"), ("9", "第 3 例.*上下界")],
)
def test_rejection_locates_failed_rule_and_clears_authorization(
    tmp_path, result, error
):
    sample, _ = example()
    app = Workspace(tmp_path / "repo", tmp_path / "out", None)
    with pytest.raises(Problem, match=error):
        app.write(
            "/api/custom/plan",
            sample | {"algorithm": f"def solve(case): return {result}"},
        )
    assert app.uploads.pending is None


def test_supplement_cannot_mask_inline_rejection_or_shift_indices():
    sample, cases = example()
    judge = (
        "\ufeff"
        + sample["evaluator"]
        + runtime.CHECK_MARKER
        + ("def feasible(case, result): return case['a'] != 2")
    )
    report = runtime.evaluate("def solve(case): return 9", judge, cases, "auto")
    assert not report["valid"] and report["score"] is None
    proof = report["artifacts"]["feasibility"]
    assert len(proof["rules"]) == 3
    assert [r["passed"] for r in proof["rows"]] == [False, True, False, True]
    assert "追加" in proof["rows"][0]["reason"]
    assert "上下界" in proof["rows"][2]["reason"]
    assert "第 4 行" in proof["rows"][2]["reason"]


def test_missing_evidence_never_passes_from_static_hits_or_score():
    sample, _ = example()
    info = feasibility.describe(
        {"evaluator.py": sample["evaluator"]}, "evaluator.py:evaluate", True
    )
    report = feasibility.file_report(info, "auto", [1], None, [[[2, False]]])
    assert report["status"] == "review" and not report["checked"]
    for mode, state in [("auto", "missing"), ("waived", "waived")]:
        result = runtime.evaluate(
            sample["algorithm"],
            "def evaluate(case,result): return result",
            [{"a": 3}],
            mode,
        )
        assert result["artifacts"]["feasibility"]["status"] == state
    old = runtime.evaluate(sample["algorithm"], sample["evaluator"], example()[1])
    assert "artifacts" not in old


def test_project_retains_metrics_and_only_certifies_declared_checks():
    files = scope.directory(Path("examples/projects/vrptw"))
    config = scope.inspect(files)["config"]
    plan = search.prepare(files, config, PRESETS["quick"], 1, check_mode="auto")
    assert plan["baseline"]["score"] == 158
    assert plan["baseline"]["metrics"]["vehicles"] == 2
    assert config["guards"] == {"vehicles": "min"}
    assert plan["validation"]["status"] == "review"
    assert any("超载" in rule["label"] for rule in plan["validation"]["rules"])
    declared = {
        "valid": True,
        "artifacts": {"feasibility": {"checked": True, "passed": True}},
    }
    assert (
        feasibility.project_report(files, config, declared, "auto")["kind"]
        == "declared"
    )
    with pytest.raises(ValueError, match="已声明"):
        feasibility.project_report(files, config, declared, "waived")
