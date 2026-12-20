"""The project API gates launch on current local judge verification evidence."""

import sys
from threading import Event, Thread
from types import SimpleNamespace

import pytest

from algo_rsi.custom.strategy import PRESETS
from algo_rsi.projects import generated
from algo_rsi.projects import selftest as local_selftest
from algo_rsi.projects import workspace as project_workspace
from algo_rsi.server import Problem, Workspace

pytestmark = pytest.mark.skipif(
    sys.platform != "darwin", reason="macOS project sandbox required"
)
FIXED = """def evaluate(run, data):
    value = run(data[0])
    enough = value >= data[0]["minimum"]
    return dict(valid=enough, score=value if enough else None,
                direction="max", metrics={}, feedback="")
"""
CHECKER = "def feasible(case, result): return result >= case['minimum']"
SCORER = "def score(case, result): return result"
FILES = {
    "solver.py": "def solve(case): return case['minimum']",
    "judge.py": FIXED,
    "dev.json": '[{"minimum": 7}]',
    "held.json": '[{"minimum": 9}]',
}
POSITIVE = {"name": "正例", "outputs": [7], "score": 7}
NEGATIVE = {"name": "反例", "outputs": [6], "score": None}
FAIL = POSITIVE | {"score": 70}


def workspace(tmp_path):
    return Workspace(tmp_path / "repo", tmp_path / "data", None)


def inspect(app, files=FILES, *, evaluator="judge.py:evaluate"):
    meta = app.write("/api/projects/inspect", {"files": files})
    return {
        "snapshot": meta["snapshot"],
        "trusted": True,
        "config": meta["config"]
        | {
            "title": "judge gate",
            "description": "chosen problem",
            "goal": "maximize",
            "direction": "max",
            "development": "dev.json",
            "test": "held.json",
            "evaluator": evaluator,
            "targets": ["solver.py#function:solve"],
        },
    }


def selftest(app, inputs, *examples):
    return app.write("/api/projects/selftest", inputs | {"examples": list(examples)})


def plan(app, inputs, **kwargs):
    return app.write(
        "/api/projects/plan",
        inputs | {"strategy": PRESETS["quick"], "limit": 2} | kwargs,
    )


def start(app, planned):
    return app.write(
        "/api/projects/start",
        {"ticket": planned["ticket"], "confirm": planned["token"], "consent": True},
    )


def test_plan_and_selftest_share_evidence_after_renaming(tmp_path):
    app = workspace(tmp_path)
    inputs = inspect(app)
    examples = [POSITIVE, NEGATIVE]
    assert selftest(app, inputs, *examples)["status"] == "passed"
    renamed = inputs | {"config": inputs["config"] | {"title": "别的实验名称"}}
    assert plan(app, renamed, examples=examples)["selftestGate"]["status"] == "passed"

    for field, value in (
        ("description", "修改评测定义"),
        ("targets", ["solver.py#module"]),
        ("searchGuards", {"distance": "min"}),
    ):
        config = renamed["config"] | {field: value}
        binding = app.projects.selftests.binding(inputs["snapshot"], renamed["config"])
        assert app.projects.selftests.binding(inputs["snapshot"], config) != binding
    assert plan(app, renamed, examples=[FAIL, NEGATIVE])["selftestGate"]["blocked"]
    app.close()


def test_failed_existing_judge_test_blocks_even_with_valid_baseline(tmp_path):
    app = workspace(tmp_path)
    inputs = inspect(app)
    initial = plan(app, inputs)
    assert initial["selftestGate"]["status"] == "untested"
    report = selftest(app, inputs, FAIL, NEGATIVE)
    assert report["status"] == "failed"
    assert report["rows"][0]["score"] == 7
    assert report["selftestGate"]["blocked"]
    with pytest.raises(Problem, match="计划失效"):
        start(app, initial)
    blocked = plan(app, inputs)
    assert blocked["baseline"]["score"] == 7
    assert blocked["selftestGate"]["status"] == "failed"
    assert selftest(app, inputs)["selftestGate"]["status"] == "failed"
    with pytest.raises(Problem, match="与预期不符"):
        start(app, plan(app, inputs))

    # A new app instance, fresh filesystem import and edited configuration
    # cannot erase a real judge failure.
    app = workspace(tmp_path)
    again = inspect(app, FILES | {"README.md": "updated"})
    again["config"]["goal"] = "refined objective"
    blocked = plan(app, again)
    assert blocked["selftestGate"]["status"] == "stale"
    with pytest.raises(Problem, match="重新运行"):
        start(app, blocked)
    assert not app.projects.root.exists()

    assert (
        selftest(app, again, POSITIVE, NEGATIVE)["selftestGate"]["status"] == "passed"
    )
    assert (
        plan(app, again, examples=[POSITIVE, NEGATIVE])["selftestGate"]["blocked"]
        is False
    )
    stale = plan(app, again, examples=[FAIL, NEGATIVE])
    assert stale["selftestGate"]["status"] == "stale"
    with pytest.raises(Problem, match="示例已变化"):
        start(app, stale)


def test_generated_judge_requires_bound_positive_and_negative_proof(
    tmp_path, monkeypatch
):
    app = workspace(tmp_path)
    files = FILES | {generated.FILENAME: generated.compose(CHECKER, SCORER, "max")}
    inputs = inspect(app, files, evaluator=generated.ENTRY)
    assert plan(app, inputs)["selftestGate"]["status"] == "required"
    with pytest.raises(Problem, match="须通过正例和反例"):
        start(app, plan(app, inputs, examples=[]))
    negative = NEGATIVE | {"case": {"minimum": 20}, "outputs": [19]}
    positive = POSITIVE | {"case": {"minimum": 20}, "outputs": [21], "score": 21}
    assert selftest(app, inputs, positive)["selftestGate"]["status"] == "incomplete"
    with pytest.raises(Problem, match="请提供正例和反例"):
        start(app, plan(app, inputs))
    report = selftest(app, inputs, positive, negative)
    assert report["selftestGate"]["status"] == "passed"
    assert [row["score"] for row in report["rows"]] == [21, None]
    assert app.projects.snapshot[1]["dev.json"] == FILES["dev.json"]
    assert not app.projects.root.exists()

    # Verify actual acceptance through the start API without any proposal.
    monkeypatch.setattr(app.projects, "execute", lambda *_: None)
    approved = plan(app, inputs, examples=[positive, negative])
    assert approved["baseline"]["score"] == 7
    started = start(app, approved)
    app.projects.worker.join()
    assert app.projects.folder(started["id"]).is_dir()


def test_pending_plan_in_another_session_cannot_start_during_or_after_failure(
    tmp_path, monkeypatch
):
    app, other = workspace(tmp_path), workspace(tmp_path)
    approved = plan(app, inspect(app))
    inputs = inspect(other)
    entered, proceed = Event(), Event()

    # Hold the real per-judge lock from within the judge execution callback.
    run = local_selftest.run

    def slow(*args):
        entered.set()
        assert proceed.wait(5)
        return run(*args)

    monkeypatch.setattr(local_selftest, "run", slow)
    results = []
    worker = Thread(target=lambda: results.append(selftest(other, inputs, FAIL)))
    worker.start()
    try:
        assert entered.wait(5)
        with pytest.raises(Problem, match="自测尚未完成"):
            start(app, approved)
    finally:
        proceed.set()
        worker.join(10)
    assert results[0]["status"] == "failed"
    with pytest.raises(Problem, match="与预期不符"):
        start(app, approved)
    assert not app.projects.root.exists()


def test_existing_judge_cannot_substitute_synthetic_data(tmp_path):
    app = workspace(tmp_path)
    inputs = inspect(app)
    with pytest.raises(Problem, match="仅生成的评测器"):
        selftest(app, inputs, NEGATIVE | {"case": {"minimum": 20}})


def test_execution_error_and_corrupt_saved_evidence_fail_closed(tmp_path):
    app = workspace(tmp_path)
    inputs = inspect(app)
    bad = POSITIVE | {"outputs": [7, 8]}
    report = selftest(app, inputs, bad, NEGATIVE)
    assert (
        report["execution"] == "failed" and report["selftestGate"]["status"] == "error"
    )
    with pytest.raises(Problem, match="自测执行失败"):
        start(app, plan(app, inputs))

    applied = selftest(app, inputs, POSITIVE, NEGATIVE)
    assert applied["selftestGate"]["status"] == "passed"
    approved = plan(app, inputs, examples=[POSITIVE, NEGATIVE])
    (evidence,) = app.projects.selftests.root.glob("*.json")
    evidence.write_text("{}")
    with pytest.raises(Problem, match="自测执行失败"):
        start(app, approved)
    assert not app.projects.root.exists()


@pytest.mark.parametrize("use_generated", [False, True])
def test_passing_proof_requires_examples_on_reimport_and_empty_selftest_revokes(
    tmp_path, use_generated
):
    app = workspace(tmp_path)
    files, evaluator = FILES, "judge.py:evaluate"
    if use_generated:
        files = files | {generated.FILENAME: generated.compose(CHECKER, SCORER, "max")}
        evaluator = generated.ENTRY
    inputs = inspect(app, files, evaluator=evaluator)
    assert selftest(app, inputs, POSITIVE, NEGATIVE)["status"] == "passed"

    app = workspace(tmp_path)
    inputs = inspect(app, files, evaluator=evaluator)
    for payload in ({}, {"examples": []}):
        blocked = plan(app, inputs, **payload)
        assert blocked["selftestGate"]["status"] == "stale"
        with pytest.raises(Problem, match="重新运行自测"):
            start(app, blocked)

    examples = [POSITIVE, NEGATIVE]
    assert plan(app, inputs, examples=examples)["selftestGate"]["status"] == "passed"
    assert selftest(app, inputs)["selftestGate"]["status"] == "stale"
    blocked = plan(app, inputs, examples=examples)
    assert blocked["selftestGate"]["status"] == "stale"
    with pytest.raises(Problem, match="重新运行自测"):
        start(app, blocked)


def test_identical_selftest_after_failure_does_not_restore_an_old_ticket(tmp_path):
    app, other = workspace(tmp_path), workspace(tmp_path)
    inputs = inspect(other)
    examples = [POSITIVE, NEGATIVE]
    assert selftest(other, inputs, *examples)["status"] == "passed"
    approved = plan(app, inspect(app), examples=examples)
    assert selftest(other, inputs, FAIL, NEGATIVE)["status"] == "failed"
    assert selftest(other, inputs, *examples)["status"] == "passed"
    with pytest.raises(Problem, match="自测结果已变化"):
        start(app, approved)
    assert not app.projects.root.exists()


def test_rewriting_same_judge_does_not_clear_gate_for_same_solver(tmp_path):
    app = workspace(tmp_path)
    assert selftest(app, inspect(app), FAIL, NEGATIVE)["status"] == "failed"
    changed_judge = inspect(app, FILES | {"judge.py": FIXED + "\n# revised judge"})
    planned = plan(app, changed_judge)
    assert planned["selftestGate"]["status"] == "stale"
    with pytest.raises(Problem, match="重新运行自测"):
        start(app, planned)
    other = FILES | {"solver.py": "def solve(case): return 7"}
    assert plan(app, inspect(app, other))["selftestGate"]["status"] == "untested"


def test_empty_selftest_for_another_definition_does_not_revoke_pass(tmp_path):
    app = workspace(tmp_path)
    original = inspect(app)
    examples = [POSITIVE, NEGATIVE]
    assert selftest(app, original, *examples)["status"] == "passed"

    changed = original | {"config": original["config"] | {"goal": "another goal"}}
    assert selftest(app, changed)["selftestGate"]["status"] == "stale"
    assert plan(app, changed, examples=examples)["selftestGate"]["blocked"]
    assert plan(app, original, examples=examples)["selftestGate"]["status"] == "passed"


@pytest.mark.parametrize("runner", ["native", "timed"])
def test_dedicated_runner_has_an_independent_launch_gate(tmp_path, monkeypatch, runner):
    app = workspace(tmp_path)
    inputs = inspect(app)
    assert selftest(app, inputs, FAIL, NEGATIVE)["status"] == "failed"

    # Replace only workspace recognition. The ordinary sandbox still runs
    # the baseline, and a no-op search worker exercises the start handoff.
    if runner == "native":
        monkeypatch.setattr(
            project_workspace,
            "gh_study",
            SimpleNamespace(registered=lambda *_: object(), full=lambda _: False),
        )
    else:
        monkeypatch.setattr(
            project_workspace, "timed", SimpleNamespace(matches=lambda *_: True)
        )
    monkeypatch.setattr(app.projects, "execute", lambda *_: None)
    prepared = plan(app, inputs)
    assert not prepared["selftestGate"]["blocked"]
    launched = start(app, prepared)
    app.projects.worker.join()
    assert app.projects.folder(launched["id"]).is_dir()


def test_tab_scoped_tickets_and_restart_recovery(tmp_path, monkeypatch):
    app = workspace(tmp_path)
    origin = {"draftId": "a" * 32, "files": FILES}
    inputs = inspect(app)
    meta = app.write("/api/projects/inspect", origin)
    first = inputs | {"draftId": origin["draftId"]}
    examples = [POSITIVE, NEGATIVE]
    assert selftest(app, first, *examples)["status"] == "passed"
    other = {"draftId": "b" * 32, "files": FILES}
    second = app.write("/api/projects/inspect", other)
    approved = plan(app, first, examples=examples)
    assert not approved["selftestGate"]["blocked"]
    peer = inputs | {"snapshot": second["snapshot"], "draftId": other["draftId"]}
    assert selftest(app, peer, *examples)["status"] == "passed"
    assert not plan(app, peer, examples=examples)["selftestGate"]["blocked"]
    assert selftest(app, peer, FAIL, NEGATIVE)["status"] == "failed"
    assert plan(app, peer, examples=[FAIL, NEGATIVE])["selftestGate"]["blocked"]
    app.write("/api/projects/inspect", other)
    monkeypatch.setattr(app.projects, "execute", lambda *_: None)
    start(app, approved)
    app.projects.worker.join()
    app.close()

    app = workspace(tmp_path)
    with pytest.raises(Problem, match="草稿已过期") as expired:
        plan(app, first)
    assert expired.value.status == 410
    with pytest.raises(Problem, match="计划失效"):
        start(app, approved)
    restore = origin | {"restore": meta["draftStamp"]}
    with pytest.raises(Problem, match="有变化"):
        app.write(
            "/api/projects/inspect", restore | {"files": FILES | {"dev.json": "[]"}}
        )
    with pytest.raises(Problem, match="草稿已过期"):
        plan(app, first)
    assert (
        app.write("/api/projects/inspect", restore)["draftStamp"] == meta["draftStamp"]
    )
    assert plan(app, first, examples=examples)["selftestGate"]["blocked"]
    assert selftest(app, first, *examples)["status"] == "passed"
    fresh = plan(app, first, examples=examples)
    assert not fresh["selftestGate"]["blocked"]
    assert fresh["ticket"] != approved["ticket"]
    with pytest.raises(Problem, match="计划失效"):
        start(app, approved)
    app.close()
