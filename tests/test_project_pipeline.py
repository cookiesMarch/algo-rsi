"""Exercise two actual OpenEvolve workers and Python projects without paid calls."""

import asyncio
import json
import sys
from pathlib import Path

import pytest

from algo_rsi.agent import CodexAgent, routing
from algo_rsi.custom.strategy import PRESETS
from algo_rsi.experiment.records import now
from algo_rsi.projects import history, pipeline, scope, search

pytestmark = pytest.mark.skipif(
    sys.platform != "darwin", reason="macOS project sandbox"
)


@pytest.fixture
def trace_runner(tmp_path, monkeypatch):
    trace = tmp_path / "trace.jsonl"
    evaluator = tmp_path / "local_evaluator.py"
    evaluator.write_text(
        f"TRACE = {str(trace)!r}\n"
        + """import json
import time
from pathlib import Path
from algo_rsi.projects import task
from algo_rsi.projects.worker import evaluate as real_evaluate

def mark(stage, name):
    with Path(TRACE).open("a") as stream:
        stream.write(json.dumps([stage, name, time.monotonic()]) + "\\n")

def evaluate(program_path, *, directory):
    measure = task.measure

    def traced(files, config, child, **kwargs):
        name = config["title"]
        mark("eval_begin",name)
        try:
            time.sleep(0.4)
            return measure(files, config, child, **kwargs)
        finally:
            mark("eval_end",name)

    task.measure = traced
    try:
        return real_evaluate(program_path, directory=directory)
    finally:
        task.measure = measure
"""
    )
    original_controller = search.controller_for

    def controller(folder, algorithm, db, client, path, provider, length, **options):
        return original_controller(
            folder, algorithm, db, client, str(evaluator), provider, length, **options
        )

    monkeypatch.setattr(search, "controller_for", controller)
    return trace


def create_channel(root, role, trace, *, quota=False, admit=None, finish=None):
    cli = root / role
    cli.write_text(
        f"#!{sys.executable} -S\n"
        + f"TRACE = {str(trace)!r}\nROLE = {role!r}\nQUOTA = {quota!r}\n"
        + r"""
import json
import sys
import time
from pathlib import Path

def mark(stage):
    with Path(TRACE).open("a") as stream:
        stream.write(json.dumps([stage, ROLE, time.monotonic()]) + "\n")

prompt = sys.stdin.read()
request = json.loads(prompt.splitlines()[-1])
verify = "LEFT_PUBLIC" if ROLE == "left" else "RIGHT_PUBLIC"
unexpected = "RIGHT_PUBLIC" if ROLE == "left" else "LEFT_PUBLIC"
assert verify in prompt and unexpected not in prompt
assert "PRIVATE_INPUT" not in prompt
mark("proposal_begin")
time.sleep(0.25)
mark("proposal_end")
if QUOTA:
    print(json.dumps({"type":"error","message":"You have hit your usage limit"}))
    sys.exit(1)
i = int(request["id"][1:])
text = json.dumps({"hypothesis":"local", "changes":{
    "solver.py#module": f"def solve(payload):\n    return payload + {i}\n"
}})
print(json.dumps({"type":"thread.started", "thread_id":"local"}))
print(json.dumps({"type":"turn.started"}))
print(json.dumps({"type":"item.completed", "item":{"type":"agent_message", "text":text}}))
print(json.dumps({"type":"turn.completed", "usage":{"output_tokens":1}}))
"""
    )
    cli.chmod(0o700)
    files = {
        "solver.py": "def solve(payload):\n    return payload\n",
        "judge.py": "def evaluate(run, data):\n"
        "    return {'valid': True, 'score': run(data['value']), "
        "'direction':'max', 'metrics':{}, 'feedback':'ok'}\n",
        "dev.json": json.dumps(
            {"value": 3 if role == "left" else 30, "protected": "PRIVATE_INPUT"}
        ),
        "test.json": json.dumps(
            {"value": 9 if role == "left" else 90, "protected": "PRIVATE_INPUT"}
        ),
    }
    config = scope.manifest({}) | {
        "title": role,
        "description": role.upper() + "_PUBLIC",
        "goal": "Improve",
        "direction": "max",
        "entry": "solver.py:solve",
        "evaluator": "judge.py:evaluate",
        "guards": {},
        "development": "dev.json",
        "test": "test.json",
        "targets": ["solver.py#module"],
    }
    policy = routing.snapshot()
    strategy = PRESETS["quick"] | {"iterations": 2, "patience": 0}
    plan = search.prepare(
        files, config, strategy, 2, model_policy=policy, contextual=True
    )
    folder = root / ({"left": "a", "right": "b"}[role] * 32)
    record = search.begin(folder, files, plan)
    trial = search.Trial(
        folder,
        files,
        record,
        {
            model: CodexAgent(model=model, executable=str(cli))
            for model in policy["weights"]
        },
    )

    def accept(event):
        event["at"] = now()
        return True

    return pipeline.Channel(trial, admit or accept, finish or (lambda: None))


def check_intervals(rows, prefix):
    starts = {}
    intervals = []
    for event, lane, time in rows:
        if event == prefix + "_begin":
            assert not starts
            starts[lane] = time
        elif event == prefix + "_end":
            intervals.append((lane, starts.pop(lane), time))
    assert not starts
    return intervals


def test_pipeline_overlaps_only_different_phases_and_replays(
    tmp_path, monkeypatch, trace_runner
):
    left = create_channel(tmp_path, "left", trace_runner)
    right = create_channel(tmp_path, "right", trace_runner)
    original_assess = search.task.assess

    def assess(files, config, winner, **kwargs):
        assert len(trace_runner.read_text().splitlines()) == 16
        return original_assess(files, config, winner, **kwargs)

    monkeypatch.setattr(search.task, "assess", assess)
    assert asyncio.run(pipeline.run(left, right)) == (None, None)
    rows = [json.loads(line) for line in trace_runner.read_text().splitlines()]
    proposals = check_intervals(rows, "proposal")
    evaluations = check_intervals(rows, "eval")
    assert len(proposals) == len(evaluations) == 4
    assert any(
        a != b and max(p0, e0) < min(p1, e1)
        for a, p0, p1 in proposals
        for b, e0, e1 in evaluations
    )
    for channel in (left, right):
        record = history.load(channel.trial.folder)
        assert record["stopReason"] == "iterations"
        assert len(record["events"]) == 2
        assert record["testReport"]["passed"]
        assert search.verify(channel.trial.folder)["verified"]


def test_quota_does_not_admit_partner(tmp_path, trace_runner):
    left = create_channel(tmp_path, "left", trace_runner, quota=True)
    right = create_channel(tmp_path, "right", trace_runner)
    status, blocked = asyncio.run(pipeline.run(left, right))
    assert status is None and isinstance(blocked, pipeline.PartnerBlocked)
    assert left.trial.record["stopReason"] == "quota"
    assert right.trial.record["events"] == []
    assert right.trial.record["status"] == "interrupted"
    assert right.trial.record["testReport"] is None
    assert all(
        json.loads(line)[1] == "left" for line in trace_runner.read_text().splitlines()
    )
    assert search.verify(left.trial.folder)["verified"]


def test_manual_rejection_releases_slot(tmp_path, trace_runner):
    left = create_channel(
        tmp_path, "left", trace_runner, admit=lambda _: False, finish=now
    )
    right = create_channel(tmp_path, "right", trace_runner)
    assert asyncio.run(pipeline.run(left, right)) == (None, None)
    assert (
        left.trial.record["stopReason"] == "manual"
        and left.trial.record["events"] == []
    )
    assert right.trial.record["stopReason"] == "iterations"
    assert search.verify(left.trial.folder)["verified"]


def test_abandoned_evaluator_lease_fails_closed(tmp_path):
    with pytest.raises(ValueError, match="lost worker"):
        path = Path(tmp_path) / "slot"
        path.touch()
        with pipeline.evaluation_slot(path, float("inf")):
            raise ValueError("lost worker")
    with (
        pytest.raises(RuntimeError, match="前一评测异常中断"),
        pipeline.evaluation_slot(path, float("inf")),
    ):
        pytest.fail("abandoned evaluation was replaced")


class UnavailableProvider:
    def request(self, prompt, decode):
        raise RuntimeError("injected loss before receipt")


def test_missing_receipt_seals_both_channels(tmp_path, trace_runner):
    finished = []
    left = create_channel(
        tmp_path, "left", trace_runner, finish=lambda: finished.append("left")
    )
    right = create_channel(
        tmp_path, "right", trace_runner, finish=lambda: finished.append("right")
    )
    left.trial.provider = {name: UnavailableProvider() for name in left.trial.provider}
    outcomes = asyncio.run(pipeline.run(left, right))
    assert all(isinstance(outcome, Exception) for outcome in outcomes)
    assert len(finished) == 2 and set(finished) == {"left", "right"}
    assert left.trial.record["events"][0]["providerStarted"]
    assert not left.trial.record["events"][0]["receiptPreserved"]
    assert right.trial.record["events"] == []
    assert left.trial.record["status"] == right.trial.record["status"] == "interrupted"
    assert not trace_runner.exists()


@pytest.mark.parametrize("limited", ["left", "right"])
def test_pipeline_rejects_search_time_limit_before_either_lane(
    tmp_path, trace_runner, limited
):
    left = create_channel(tmp_path, "left", trace_runner)
    right = create_channel(tmp_path, "right", trace_runner)
    channel = left if limited == "left" else right
    channel.trial.record["strategy"] = channel.trial.record["strategy"] | {"seconds": 1}
    with pytest.raises(ValueError, match="关闭实验时长上限"):
        asyncio.run(pipeline.run(left, right))
    assert "initial" not in left.trial.record
    assert "initial" not in right.trial.record
    assert not trace_runner.exists()
