"""Intake, local judge checks and a full offline proposal with a pinned dependency."""

import io
import json
import sys
import zipfile

import pytest

from algo_rsi.projects import history, intake
from algo_rsi.server import Problem, Workspace


def starter():
    with zipfile.ZipFile(io.BytesIO(intake.template())) as z:
        return {
            name.removeprefix("rsi-starter/"): z.read(name).decode()
            for name in z.namelist()
        }


def test_configured_plain_and_ambiguous_import():
    files = starter()
    result = intake.inspect(files)
    assert result["intake"]["issues"] == []
    assert result["intake"]["version"] == 1
    del files["rsi.json"]
    plain = intake.inspect(files)
    assert not plain["intake"]["configured"]
    for name in ("development", "test", "targets", "entry", "evaluator"):
        assert plain["config"][name] == result["config"][name]
    del files["dev.json"]
    files["other.py"] = "def solve(payload): return None"
    files["data/holdout.json"] = "[]"
    uncertain = intake.inspect(files)
    assert uncertain["config"]["development"] == ""
    assert uncertain["config"]["entry"] == ""
    assert {"development", "entry", "scope"} <= {
        i["field"] for i in uncertain["intake"]["issues"]
    }


@pytest.mark.parametrize("helper", ["cost", "evaluate"])
def test_two_argument_solver_helper_is_not_a_judge(helper):
    files = {
        "solver.py": f"from metric import {helper}\ndef solve(case):\n    return {helper}(case['a'], case['b'])\n",
        "metric.py": f"def {helper}(a, b):\n    return abs(a - b)\n",
        "dev.json": '{"a":2,"b":3}',
    }
    meta = intake.inspect(files)
    assert "metric.py:" + helper in meta["entries"]
    assert meta["config"]["evaluator"] == meta["config"]["goal"] == ""
    assert {"evaluator", "goal"} <= {i["field"] for i in meta["intake"]["issues"]}


@pytest.mark.parametrize(
    ("name", "args", "callback", "data"),
    [
        ("evaluate", "run, data, *, scale=1", "run", "data"),
        ("assess", "candidate, problem", "candidate", "problem"),
    ],
)
def test_judge_inference_keeps_call_and_score_contract(name, args, callback, data):
    files = {
        "solver.py": "def solve(case):\n    return case['target']\n",
        "judging.py": (
            f"def {name}({args}):\n"
            f"    score = {callback}({data})\n"
            "    return dict(valid=True, score=score, direction='max', metrics={}, feedback='')\n"
        ),
        "dev.json": '{"target":3}',
    }
    meta = intake.inspect(files)
    assert meta["config"]["evaluator"] == "judging.py:" + name
    assert meta["config"]["direction"] == "max"


def test_unconfigured_judge_delegates_to_local_callback_with_result_variable():
    files = {
        "solver.py": "def solve(case):\n    return case['target']\n",
        "judging.py": (
            "def evaluate(candidate, cases):\n"
            "    return score_cases(candidate, cases)\n"
            "def score_cases(run_candidate, payload):\n"
            "    score = run_candidate(payload)\n"
            "    summary = dict(valid=True, score=score, direction='min', metrics={}, feedback='')\n"
            "    return summary\n"
        ),
        "helper.py": "def distance(a, b):\n    return abs(a-b)\n",
        "dev.json": '{"target":3}',
    }
    meta = intake.inspect(files)
    assert meta["config"]["evaluator"] == "judging.py:evaluate"


@pytest.mark.parametrize(
    ("path", "source", "message"),
    [
        ("rsi.json", '{"schemaVersion":2}', "schemaVersion"),
        ("rsi.json", '{"targets":"solver"}', "targets"),
        ("rsi.json", '{"a":1,}', "第 1 行"),
        ("solver.py", "def solve(x):\n  return (", "solver.py 第 2 行"),
        ("solver.py", "# EVOLVE-BLOCK-START: bad", "solver.py · 代码块"),
    ],
)
def test_malformed_import_diagnosed_before_execution(path, source, message):
    with pytest.raises(ValueError, match=message):
        intake.inspect(starter() | {path: source})


@pytest.mark.skipif(sys.platform != "darwin", reason="macOS project runner required")
def test_selftest_uses_frozen_inputs_and_requires_trust(tmp_path):
    app = Workspace(tmp_path / "repo", tmp_path / "data", None)
    files = starter()
    meta = app.write("/api/projects/inspect", {"files": files})
    data = {
        "snapshot": meta["snapshot"],
        "config": meta["config"],
        "trusted": True,
        "examples": json.loads(files["rsi-checks.json"]),
    }
    for override in [
        {"snapshot": "old"},
        {"trusted": False},
        {"config": data["config"] | {"development": "test.json"}},
    ]:
        with pytest.raises(Problem):
            app.write("/api/projects/selftest", data | override)
    reply = app.write("/api/projects/selftest", data)
    assert reply["status"] == "passed"
    assert [r["score"] for r in reply["rows"]] == [2, None, None]
    assert app.projects.active is app.projects.pending is None
    assert files == starter()


def test_missing_references_can_be_repaired_without_overwriting_source():
    files = starter()
    files["rsi.json"] = (
        '{"development":"none.json","entry":"old.py:solve","targets":["old.py#module"]}'
    )
    result = intake.inspect(files)
    assert {i["field"] for i in result["intake"]["issues"]} >= {
        "entry",
        "development",
        "scope",
    }
    assert not result["config"]["development"] and not result["config"]["targets"]
    assert "old.py" in files["rsi.json"]
    plain = {
        "solver.py": files["solver.py"] + "\n" + files["judge.py"],
        "dev.json": "{}",
    }
    result = intake.inspect(plain)
    assert not result["config"]["targets"]
    assert any(i["field"] == "evaluator" for i in result["intake"]["issues"])


def test_selftest_selection_does_not_parse_or_expose_the_holdout():
    files = starter() | {"test.json": "unopened"}
    cfg = intake.inspect(files)["config"]
    intake.validate_test(files, cfg)
    with pytest.raises(ValueError, match="开发集"):
        intake.validate_test(files, cfg | {"test": "", "development": "test.json"})


def test_export_reserves_space_for_configuration_without_modifying_sources():
    files = starter()
    del files["rsi.json"]
    cfg = intake.inspect(files)["config"]
    files.update({f"file{i}.txt": "" for i in range(255 - len(files))})
    exported = history.delivery_files(files, cfg)
    assert len(exported) == 256 and "rsi.json" not in files
    assert json.loads(exported["rsi.json"]) == cfg
    with pytest.raises(ValueError, match="256"):
        history.delivery_files(files | {"extra.txt": ""}, cfg)


@pytest.mark.parametrize("limit", ["count", "bytes"])
def test_legacy_full_snapshot_download_without_manifest(monkeypatch, limit):
    files = starter()
    del files["rsi.json"]
    cfg = intake.inspect(files)["config"]
    if limit == "count":
        files.update({f"f{i}.txt": "" for i in range(256 - len(files))})
    else:
        room = 4 * 1024**2 - sum(len(text.encode()) for text in files.values())
        for i in range(4):
            files[f"f{i}.txt"] = "x" * min(room, 1024**2)
            room -= len(files[f"f{i}.txt"])
    monkeypatch.setattr(history, "snapshot", lambda *_: files)
    monkeypatch.setattr(
        history,
        "select",
        lambda *_: {"sha": "old", "sources": history.changed(files, cfg)},
    )
    blob = history.download(None, {"config": cfg}, "P00")
    with zipfile.ZipFile(io.BytesIO(blob)) as bundle:
        assert {k: bundle.read(k).decode() for k in bundle.namelist()} == files


def test_score_direction_comes_from_the_selected_return_contract():
    files = {
        "solver.py": "def solve(case): return 1",
        "judge.py": """
def evaluate(run, data):
    def unused():
        return {"direction": "min"}
    return aggregate(run, data)
def aggregate(run, data):
    result = dict(valid=True, score=run(data), direction='max', metrics={}, feedback='')
    return result
def other(run, data):
    return dict(valid=True, score=run(data), direction='min', metrics={}, feedback='')
""",
        "dev.json": "{}",
    }
    meta = intake.inspect(files)
    assert meta["config"]["direction"] == "max"
    assert meta["intake"]["scoreDirections"]["judge.py:other"] == ["min"]
    conflict = intake.inspect(files | {"rsi.json": '{"direction":"min"}'})
    assert conflict["config"]["direction"] == "min"
    assert any(i["field"] == "direction" for i in conflict["intake"]["issues"])


@pytest.mark.parametrize("mode", ["'min' if data else 'max'", "data['direction']"])
def test_unclear_direction_needs_a_decision(mode):
    meta = intake.inspect(
        {
            "solver.py": "def solve(case): return 1",
            "judge.py": "def evaluate(run,data):\n"
            f"    return dict(valid=True,score=run(data),direction={mode},metrics={{}},feedback='')",
            "dev.json": "{}",
        }
    )
    assert meta["config"]["direction"] == "min"  # legacy API fallback
    assert not meta["config"]["goal"]
    assert "direction" not in meta["intake"]["configured"]
    assert not meta["intake"]["scoreDirections"].get("judge.py:evaluate")
    assert any(i["field"] == "direction" for i in meta["intake"]["issues"])


@pytest.mark.skipif(sys.platform != "darwin", reason="macOS project runner required")
def test_dynamic_direction_conflict_requires_new_preflight(tmp_path):
    from algo_rsi.custom.strategy import PRESETS

    app = Workspace(tmp_path / "repo", tmp_path / "data", None)
    files = {
        "solver.py": "def solve(item): return item['value']",
        "judge.py": """def evaluate(run, data):
    return dict(valid=True, score=run(data), direction=data["mode"], metrics={}, feedback="")
""",
        "dev.json": '{"mode":"max","value":12}',
        "rsi.json": '{"goal":"maximize value","description":"local metric","direction":"min"}',
    }
    inspected = app.write("/api/projects/inspect", {"files": files})
    config = inspected["config"]
    assert config["direction"] == "min"
    request = {
        "snapshot": inspected["snapshot"],
        "trusted": True,
        "config": config,
        "strategy": PRESETS["quick"],
        "limit": 2,
    }
    with pytest.raises(Problem, match="评测器实际返回的主分方向为 max"):
        app.write("/api/projects/plan", request)
    assert app.projects.pending is None
    request["config"] = config | {"direction": "max"}
    result = app.write("/api/projects/plan", request)
    assert result["baseline"]["score"] == 12
    assert result["baseline"]["direction"] == "max"
    assert app.projects.active is None and not app.projects.root.exists()


def test_entry_options_exclude_helpers_and_respect_configured_public_contracts():
    files = starter()
    files["solver.py"] += """
from helper import prepare
def internal(x): return prepare(x)
def alternative(payload, *, mode=0): return internal(payload)
def wrong(x, y): return x+y
"""
    files["helper.py"] = "def prepare(x): return x"
    files["judge.py"] += """
def invalid(message, *, checked=True): return False
def other(run, data): return evaluate(run, data)
"""
    meta = intake.inspect(files)
    assert meta["intake"]["entryOptions"] == {
        "entry": ["solver.py:solve", "solver.py:alternative"],
        "evaluator": ["judge.py:evaluate", "judge.py:other"],
    }
    assert meta["config"]["entry"] == "solver.py:solve"
    assert meta["config"]["evaluator"] == "judge.py:evaluate"


@pytest.mark.parametrize(
    "cli_args, imports, target",
    [
        ("", "import scorecard", "scorecard.score"),
        ("argv=None", "from scorecard import score", "score"),
    ],
)
def test_entry_options_keep_cli_called_solver_and_external_judge_wrapper(
    cli_args, imports, target
):
    files = {
        "solver.py": (
            "def dispatch(problem): return problem['n']\n"
            f"def cli({cli_args}): print(dispatch({{'n':1}}))\n"
        ),
        "judge.py": (
            f"{imports}\n"
            f"def evaluate(candidate, cases): return {target}(candidate, cases)"
        ),
        "scorecard.py": (
            "def score(run, data): return dict(valid=True, score=run(data), "
            "direction='min', metrics={}, feedback='')"
        ),
        "dev.json": '{"n": 1}',
    }
    meta = intake.inspect(files)
    assert meta["config"]["entry"] == "solver.py:dispatch"
    assert meta["config"]["evaluator"] == "judge.py:evaluate"
    for key in ("entry", "evaluator"):
        assert meta["config"][key] in meta["intake"]["entryOptions"][key]
