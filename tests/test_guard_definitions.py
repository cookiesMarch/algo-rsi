from pathlib import Path

import pytest

from algo_rsi.projects import gh_study, intake, scope


@pytest.mark.parametrize(
    ("folder", "key", "label"),
    [
        ("projects/forecast", "peak_error", "单点最大绝对误差"),
        ("projects/inventory", "lost", "缺货总件数"),
        ("gh1000-e", "vehicles1", "车次"),
    ],
)
def test_display_evidence_uses_actual_evaluator(folder, key, label):
    files = scope.directory(Path("examples") / folder)
    cfg = intake.inspect(files)["config"]
    native = gh_study.registered(files, cfg)
    defs = intake.guard_definitions(files, cfg, native)
    assert defs[key]["label"] == label
    if native:
        assert set(defs) == set(cfg["guards"]) == set(cfg["searchGuards"])
        assert [d["index"] for d in defs.values()] == list(range(1, 7))
        assert all(d["count"] == 6 and d["scope"] == "instance" for d in defs.values())
    else:
        assert defs[key]["scope"] == "metric"
        assert intake.guard_definitions(files, cfg | {"goal": ""}, None) == {}


def test_numeric_suffix_never_identifies_instances_and_metadata_never_executes():
    judge = """
METRIC_LABELS = {"part1":"失效率","part2":"波动率","unknown":"未返回"}
raise RuntimeError("must not run")
def evaluate(run, data):
    return {"metrics": {"part1":0,"part2":0,"vehicles1":0,"vehicles2":0}}
"""
    cfg = {"evaluator": "metrics.py:evaluate", "goal": "车次不增加"}
    defs = intake.guard_definitions({"metrics.py": judge}, cfg, None)
    assert set(defs) == {"part1", "part2"}
    assert defs["part1"]["label"] == "失效率"
    assert defs["part1"]["group"] != defs["part2"]["group"]
    assert all(d["scope"] == "metric" for d in defs.values())


def test_unrecognized_runner_cannot_inherit_vehicle_labels():
    from types import SimpleNamespace

    assert gh_study.guard_definitions(object()) == {}
    assert gh_study.guard_definitions(SimpleNamespace(SPEC={"stages": [6]})) == {}
