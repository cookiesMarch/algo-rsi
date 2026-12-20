"""Complete mechanisms are transported locally and replay with the same digest."""

import asyncio
import json
import sys
from hashlib import sha256

import pytest
from test_e_discovery import _cases_for_development, fake_solve

from algo_rsi.agent import CodexAgent, routing
from algo_rsi.experiment.records import digest, now
from algo_rsi.projects import gh_b, gh_e, gh_e_runner, history, mechanisms, search


def test_linked_complete_units_and_bounded_patches():
    original = {
        "alg.py#module": "class Run:\n    def search(self):\n        return 0\n",
        "ops.py#module": "",
    }
    candidate = {
        "alg.py#module": "class Run:\n    def search(self):\n        return improve()\n",
        "ops.py#module": "def improve():\n    return 1\n",
    }
    report = mechanisms.compare(original, candidate)
    (group,) = report["mechanisms"]
    assert [u["reference"] for u in group["units"]] == [
        "    def search(self):\n        return improve()\n",
        candidate["ops.py#module"],
    ]
    assert mechanisms.evidence(report)["mechanismSha256"] == [group["sha256"]]
    assert mechanisms.compare(original, candidate, limit=1)["omittedUnits"] == 2
    with pytest.raises(ValueError, match="授权选区"):
        mechanisms.compare(original, candidate | {"judge.py#module": "secret"})
    source = "def solve():\n" + "".join(f"    item = {i}\n" for i in range(500))
    revised = source.replace("item = 100", "item = 900").replace(
        "item = 399", "item = 999"
    )
    bounded = mechanisms.compare({"alg": source}, {"alg": revised}, limit=370)
    assert bounded["omittedHunks"] == 1
    assert bounded["mechanisms"][0]["units"][0]["patch"].startswith("@@ ")
    assert "+    item = 900" in bounded["mechanisms"][0]["units"][0]["patch"]


@pytest.mark.parametrize("mode", ["native", "adaptive"])
def test_full_modes_preview_worker_receipt_and_replay(tmp_path, monkeypatch, mode):
    files, config = gh_e._reference()
    holdout = '[{"case":"HOLDOUT_SECRET"}]'
    files |= {config["test"]: holdout}
    monkeypatch.setattr(gh_e, "PROJECT_SHA", digest(files))
    monkeypatch.setattr(gh_e, "TEST_SHA", sha256(holdout.encode()).hexdigest())
    monkeypatch.setattr(gh_b, "_cases", _cases_for_development)
    monkeypatch.setattr(gh_e_runner, "check_environment", lambda: None)
    monkeypatch.setattr(gh_e_runner, "solve", fake_solve)
    evaluator = tmp_path / "local_eval.py"
    evaluator.write_text("""from algo_rsi.projects import gh_b, gh_e_runner
from algo_rsi.projects.worker import evaluate as real_evaluate
from test_e_discovery import _cases_for_development, fake_solve

def evaluate(program_path, *, directory):
    gh_b._cases = _cases_for_development
    gh_e_runner.solve = fake_solve
    return real_evaluate(program_path, directory=directory)
""")
    controller = search.controller_for

    def local_controller(
        folder, algorithm, db, client, path, provider, length, **options
    ):
        return controller(
            folder, algorithm, db, client, str(evaluator), provider, length, **options
        )

    monkeypatch.setattr(search, "controller_for", local_controller)
    cli = tmp_path / "local-cli"
    cli.write_text(
        f"#!{sys.executable} -S\n"
        + r"""
import json
import sys
from pathlib import Path

prompt = sys.stdin.read()
header = "Task and anonymized development evidence\n"
turn = json.loads(prompt.split(header, 1)[1].splitlines()[0])["id"]
Path(__file__).with_name(turn + ".stdin").write_text(prompt)
parent = json.loads(prompt.split("Editable parent regions\n", 1)[1])
before = next(line.strip() for line in parent["policy.py#module"].splitlines()
              if line.strip().endswith(", 10, 40, 1"))
value = 32 + int(turn[1:])
response = {"hypothesis": "local", "edits": [
    {"region": "policy.py#module", "before": before, "after": f"return {value}, 10, 40, 1"},
]}
print(json.dumps({"type":"thread.started", "thread_id":"local"}))
print(json.dumps({"type":"turn.started"}))
print(json.dumps({"type":"item.completed", "item":{"type":"agent_message", "text":json.dumps(response)}}))
print(json.dumps({"type":"turn.completed","usage":{"output_tokens":5}}))
"""
    )
    cli.chmod(0o700)
    strategy = json.loads(files["strategy.json"])["strategy"] | {
        "qualitySearch": True,
        "searchMode": mode,
        "islands": 1,
        "seed": 7,
    }
    policy = routing.snapshot()
    plan = search.prepare(files, config, strategy, 6, model_policy=policy)
    folder = tmp_path / ("b" * 32)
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

    def admit(event):
        event["at"] = now()
        return True

    asyncio.run(trial.run(admit, lambda: None))
    assert record["stopReason"] == "calls"
    assert (tmp_path / "P01.stdin").read_text() == plan["promptPreview"]
    # OpenEvolve prefetches from the initial population. A sampled reference
    # cannot refer to an implementation that had not been evaluated yet.
    first, second, *later = record["events"]
    assert not first["referenceIds"] and not second["referenceIds"]
    assert second["selectionEvidence"]["sampledAfter"] == 0
    references = [e for e in later if e["referenceIds"]]
    assert references
    for event in references:
        assert event["selectionEvidence"]["sampledAfter"] > 0
        label = event["id"]
        stdin = (tmp_path / (label + ".stdin")).read_text()
        receipt = history.select(folder, record, label)["receipt"]
        assert stdin == receipt["prompt"]
        assert sha256(stdin.encode()).hexdigest() == event["promptSha256"]
        assert "HOLDOUT_SECRET" not in stdin and "NODE_COORD_SECTION" not in stdin
        adaptive = mode == "adaptive"
        assert ('"mechanisms":' in stdin) == adaptive
        assert ("mechanismSha256" in event["references"][0]) == adaptive
    search.Trial(folder, files, record, None).verify()


@pytest.mark.parametrize(
    "from_extra,to_extra", [("", "def added(): pass\n"), ("def removed(): pass\n", "")]
)
def test_changed_definition_set_and_reordered_shared_units(from_extra, to_extra):
    first = "def first(): return 1\n"
    second = "def second(): return 2\n"
    old = first + from_extra + second
    new = second + to_extra + first
    report = mechanisms.compare({"module": old}, {"module": new})
    (group,) = report["mechanisms"]
    (unit,) = group["units"]
    assert unit["unit"] == "reordered region"
    assert unit["reference"] == new
