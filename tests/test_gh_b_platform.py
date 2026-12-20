"""Platform guards for the registered GH1000 experiment."""

import json

import pytest

from algo_rsi.projects import gh_b, gh_native, scope, search, worker
from algo_rsi.rules import RuleError


@pytest.fixture
def project():
    files = scope.directory(gh_b.ROOT)
    return files, scope.manifest(files), json.loads(files["strategy.json"])["strategy"]


def test_registered_plan_uses_only_public_policy_context(project, monkeypatch):
    files, config, strategy = project
    monkeypatch.setattr(gh_native, "check_environment", lambda: None)
    plan = search.prepare(files, config, strategy, 1000)
    assert plan["study"] == gh_b.SPEC
    assert plan["baseline"]["score"] == 0
    request = worker.prompt(
        config,
        plan["preview"],
        {"feedback": [{"id": "P01", "score": 1, "feedback": "private dataset"}]},
        read_only=plan["proposalContext"],
        native=True,
    )
    payload = json.loads(request.splitlines()[-1])
    assert set(payload["regions"]) == set(config["targets"])
    assert payload["feedback"] == [{"id": "P01", "score": 1}]
    assert all(
        text not in request for text in ("judge.py", "test.json", "private dataset")
    )


def test_native_budget_and_out_of_scope_return_are_rejected(project):
    files, config, strategy = project
    with pytest.raises(ValueError, match="1–1000"):
        search.prepare(files, config, strategy, 1001)
    with pytest.raises(ValueError, match="1–3600"):
        search.prepare(files, config, strategy | {"seconds": 3601}, 1000)
    with pytest.raises(ValueError, match="1–3"):
        scope.solve_limit({"solverSeconds": 5})
    with pytest.raises(RuleError, match="invalid_response"):
        worker.decode(
            json.dumps(
                {
                    "hypothesis": "越界调用",
                    "changes": {"policy.py#block:search": "    return costs.fake()\n"},
                }
            ),
            files,
            config,
            [],
            native=True,
        )


@pytest.mark.parametrize("late_receipt", [True, False])
def test_native_deadline_keeps_last_journaled_winner(
    project, monkeypatch, tmp_path, late_receipt
):
    import asyncio
    from contextlib import contextmanager
    from hashlib import sha256

    from algo_rsi.experiment.records import now, save
    from algo_rsi.projects import history

    files, config, strategy = project
    strategy = strategy | {"seconds": 60}
    monkeypatch.setattr(gh_native, "check_environment", lambda: None)
    plan = search.prepare(files, config, strategy, 2)
    key = tmp_path / ("1" * 32)
    record = search.begin(key, files, plan, mode="offline")
    evidence = plan["baseline"] | {"score": 1, "feedback": "mock first candidate"}
    late = evidence | {"score": 2}
    clock = [0.0]
    monkeypatch.setattr(search, "monotonic", lambda: clock[0])
    monkeypatch.setattr(gh_b, "replay", lambda files, cfg, saved: saved)

    def holdout(files, cfg, winner, saved=None):
        # Keep this test entirely mock-based and ensure P02 never reaches holdout.
        assert "return stale >= params.num_iters_no_improvement" in winner["policy.py"]
        return {"passed": True, "reason": "mock independent verification"}

    monkeypatch.setattr(gh_b, "assess", holdout)
    staging = tmp_path / "staging"
    staging.mkdir()

    class Engine:
        def __init__(self, database):
            self.database = database

        def stop(self):
            pass

        async def run_evolution(self, start_iteration, max_iterations):
            grant = json.loads((staging / "grant.json").read_bytes())
            i = start_iteration
            prompt = grant["prompt"]
            response = {
                "hypothesis": "mock candidate",
                "changes": {
                    "policy.py#block:restart": (
                        f"    return stale {'>=' if i == 1 else '>'}"
                        " params.num_iters_no_improvement\n"
                    ),
                },
            }
            receipt = {
                "prompt": prompt,
                "prompt_sha256": sha256(prompt.encode()).hexdigest(),
                "elapsed_ms": 1,
                "requested_model": None,
                "model": None,
                "usage": None,
                "response": response,
                "response_text": json.dumps(response),
                "status": "ok",
            }
            path = staging / grant["id"]
            result = evidence if i == 1 else late
            if i == 1 or late_receipt:
                save(path / "receipt.json", receipt)
                save(path / "evaluation.json", result)
            candidate = scope.apply(
                files | grant["parentSources"], config, response["changes"]
            )
            self.database.apply(
                i, worker.pack(scope.preview(candidate, config)), result
            )
            clock[0] = 5.0 if i == 1 else 60.0
            if i == 2:
                raise TimeoutError("mock local deadline")

    @contextmanager
    def controller(files, cfg, database, provider, *, native):
        yield Engine(database), staging, 0

    monkeypatch.setattr(search, "controller", controller)

    def admit(event):
        event["at"] = now()
        return True

    trial = search.Trial(key, files, record, object())
    asyncio.run(trial.run(admit, lambda: None))
    assert record["stopReason"] == "time"
    assert record["best"] == record["selected"] == "P01"
    assert record["events"][-1]["verdict"] == "deadline"
    assert record["events"][-1]["evaluation"] is None
    detail = history.select(key, record, "P02")
    assert (detail["receipt"] is not None) == late_receipt
    assert not detail["sources"]
    assert search.verify(key) == {"verified": True}
