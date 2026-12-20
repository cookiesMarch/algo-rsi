"""The two inputs return to the same form without calling a model or losing scope."""

import json
from pathlib import Path

import pytest

from algo_rsi.agent import provider
from algo_rsi.custom import runtime, workspace
from algo_rsi.custom.strategy import PRESETS
from algo_rsi.projects import scope, task
from algo_rsi.server import Problem, Workspace


@pytest.fixture
def post(tmp_path, monkeypatch):
    app = Workspace(tmp_path / "repo", tmp_path / "store", None)
    monkeypatch.setattr(
        provider, "codex", lambda *_: pytest.fail("unexpected model call")
    )
    yield lambda endpoint, **kw: app.write("/api/assistant/" + endpoint, kw)
    app.close()


def route():
    files = scope.directory(Path("examples/projects/vrptw"))
    cfg = scope.inspect(files)["config"] | {
        "description": "",
        "targets": ["solver.py#block:next_stop"],
    }
    return files, cfg


def begin(post, files, cfg, upload=False):
    return post(
        "prepare",
        unified=True,
        files=files,
        config=cfg,
        upload=upload,
        strategy=PRESETS["standard"],
        limit=3,
    )


def reuse(session, **updates):
    return {
        "definition": session["definition"],
        "session": session["session"],
        "action": "reuse",
        "soft": "",
        "checker": "",
        "evaluator": "",
        "confirmed": True,
    } | updates


def test_fixed_evaluator_and_guards_survive_blank_form(post):
    files, cfg = route()
    s = begin(post, files, cfg)
    k = s["knowledge"]
    assert s["definition"]["description"]
    assert set(k["sources"]) >= {"solver.py", "judge.py", "README.md", "travel.py"}
    assert "test.json" not in k["sources"]
    assert "first_stop" in k["sources"]["solver.py"] and k["guards"] == {
        "vehicles": "min"
    }
    assert len(k["questions"]) <= 2
    applied = post("apply", **reuse(s))
    assert applied["config"]["targets"] == cfg["targets"]
    assert applied["config"]["guards"] == cfg["guards"]
    assert applied["strategy"] == PRESETS["standard"] and applied["limit"] == 3
    assert applied["files"]["judge.py"] == files["judge.py"]
    assert task.score(applied["files"], applied["config"])["score"] == 158
    with pytest.raises(Problem):
        post(
            "apply",
            **reuse(s, definition=s["definition"] | {"targets": ["judge.py#module"]}),
        )


def test_consent_and_read_write_scopes_independent(post):
    files, cfg = route()
    s = begin(post, files, cfg)
    turn = {
        "session": s["session"],
        "definition": s["definition"],
        "turn": 1,
        "mode": "chat",
        "message": "只复核目标",
        "confirmed": False,
        "consent": False,
        "read": [],
        "sample": False,
        "action": "reuse",
        "soft": "",
    }
    context = post("preview", **turn)["payload"]["context"]
    assert not context.get("sources") and not context.get("sample")
    turn.update(read=["solver.py", "judge.py"], sample=True)
    payload = post("preview", **turn)["payload"]
    assert "first_stop" in payload["context"]["sources"]["solver.py"]
    assert list(payload["context"]["regions"]) == cfg["targets"]
    assert payload["context"]["sample"] == json.loads(files["dev.json"])
    with pytest.raises(Problem):
        post("turn", **turn)
    with pytest.raises(Problem):
        post("preview", **(turn | {"read": ["test.json"]}))


def example():
    sample = workspace.samples()["sample"]
    files = {
        "algorithm.py": sample["algorithm"],
        "evaluator.py": sample["evaluator"],
        "dev.csv": sample["text"],
        "test.csv": sample["testText"],
    }
    cfg = scope.inspect(files)["config"] | {
        k: sample[k] for k in ("goal", "description", "direction")
    }
    cfg.update(
        development="dev.csv", test="test.csv", targets=["algorithm.py#function:solve"]
    )
    return files, cfg


def test_file_keeps_original_and_supports_optional_stricter_check(post):
    files, cfg = example()
    s = begin(post, files, cfg, True)
    applied = post("apply", **reuse(s))
    assert applied["upload"] and applied["files"] == files
    cases = runtime.parse_data("csv", files["dev.csv"])
    assert (
        runtime.evaluate(files["algorithm.py"], files["evaluator.py"], cases)["score"]
        == 128
    )
    body = reuse(
        s, action="supplement", checker="def feasible(case, result): return result < 8"
    )
    diff = post("changes", **(body | {"confirmed": False}))["diff"]
    assert "+def feasible" in diff
    checked = post("apply", **body)["files"]["evaluator.py"]
    assert files["evaluator.py"] in checked
    value = runtime.evaluate(files["algorithm.py"], checked, cases)
    assert value["scores"][1] is None and not value["valid"]


def test_project_supplement_preserves_metric_and_rejects_invalid(post):
    files, cfg = route()
    s = begin(post, files, cfg)
    for n, valid in [(1, False), (2, True)]:
        body = reuse(
            s,
            action="supplement",
            checker=f"def feasible(case, result): return len(result) <= {n}",
        )
        res = post("apply", **body)
        assert res["files"]["judge.py"].startswith(files["judge.py"])
        value = task.score(res["files"], res["config"])
        assert value["valid"] is valid
        if valid:
            assert value["metrics"]["vehicles"] == 2 and value["score"] == 158


@pytest.mark.parametrize("upload", [True, False])
def test_repair_existing_checker_after_rejected_trial(post, upload):
    files, cfg = example() if upload else route()
    if upload:
        files["evaluator.py"] = files["evaluator.py"].replace("\n", "\r\n")
    s = begin(post, files, cfg, upload)

    def rule(ok):
        clause = (
            ("result < 11" if ok else "result < 8")
            if upload
            else ("len(result) <= 2" if ok else "len(result) <= 1")
        )
        return "def feasible(case, result): return " + clause

    def evaluate(out):
        f = out["files"]
        if upload:
            return runtime.evaluate(
                f["algorithm.py"],
                f["evaluator.py"],
                runtime.parse_data("csv", f["dev.csv"]),
            )
        return task.score(f, out["config"])

    first = post("apply", **reuse(s, action="supplement", checker=rule(False)))
    assert not evaluate(first)["valid"]
    if upload:
        first["files"]["evaluator.py"] = first["files"]["evaluator.py"].replace(
            "\n", "\r\n"
        )
    revived = begin(post, first["files"], first["config"], upload)
    assert revived["checker"].strip() == rule(False)
    second = post("apply", **reuse(revived, action="supplement", checker=rule(True)))
    assert evaluate(second)["score"] == (128 if upload else 158)
    assert second["config"]["guards"] == cfg["guards"]
    assert "保护指标" not in second["config"]["description"]
    assert second["files"][cfg["evaluator"].split(":")[0]].startswith(
        files[cfg["evaluator"].split(":")[0]].replace("\r\n", "\n")
    )
    assert second["files"][cfg["evaluator"].split(":")[0]].count("def feasible") == 1


def test_zip_uses_final_selection_without_altering_snapshot(tmp_path, monkeypatch):
    import io
    import zipfile

    from algo_rsi.projects import history

    files, cfg = route()
    original = files["rsi.json"]
    monkeypatch.setattr(
        history,
        "select",
        lambda *_: {"sources": {"solver.py": files["solver.py"]}, "sha": "ok"},
    )
    monkeypatch.setattr(history, "snapshot", lambda *_: files.copy())
    export = history.download(tmp_path, {"config": cfg}, "P00")
    with zipfile.ZipFile(io.BytesIO(export)) as z:
        restored = scope.inspect({k: z.read(k).decode() for k in z.namelist()})
    assert restored["config"] == cfg
    assert files["rsi.json"] == original


def test_never_expand_empty_selection_or_charge_for_incompatible_replacement(post):
    files, cfg = route()
    empty = begin(post, files, cfg | {"targets": []})
    assert empty["definition"]["targets"] == [] and not empty["context"]["regions"]
    with pytest.raises(Problem):
        post("apply", **reuse(empty))
    s = begin(post, files, cfg)
    with pytest.raises(Problem, match="保护指标"):
        post(
            "preview",
            session=s["session"],
            definition=s["definition"],
            action="generate",
            mode="generate",
            soft="",
            sample=False,
            read=[],
            message="",
            turn=1,
            confirmed=True,
            consent=False,
        )


def test_generate_and_edit_for_missing_file_evaluator_without_switch(post):
    files, cfg = example()
    del files["evaluator.py"]
    s = begin(post, files, cfg | {"evaluator": ""}, True)
    d = s["definition"] | {"constraints": "integer in range"}
    fields = reuse(
        s,
        definition=d,
        action="generate",
        checker="def feasible(case, result): return case['lo'] <= result <= case['hi']",
        evaluator="def score(case, result): return abs(result-case['a'])",
    )
    out = post("apply", **fields)
    assert out["upload"] and out["config"]["evaluator"] == "evaluator.py:evaluate"
    assert (
        runtime.evaluate(
            files["algorithm.py"],
            out["files"]["evaluator.py"],
            runtime.parse_data("csv", files["dev.csv"]),
        )["score"]
        == 0
    )
    again = begin(post, out["files"], out["config"], True)
    assert "def score" in again["evaluator"] and "def feasible" in again["checker"]
