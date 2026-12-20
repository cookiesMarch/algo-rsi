import json
from copy import deepcopy

import pytest

from algo_rsi.projects.exploration_memory import summarize


def _record():
    config = {
        "direction": "min",
        "searchGuards": {"one_metric": "min"},
        "test": "/private/holdout-input",
    }
    baseline = {
        "valid": True,
        "score": 456,
        "metrics": {"one_metric": 95},
        "diagnostics": {"self-reported": 99999999},
        "artifacts": {
            "instances": [
                {
                    "name": "private_case",
                    "runs": 95,
                    "valid": True,
                    "observation": {"trace": [[1, 500, 95], [4_100_000_001, 400, 95]]},
                    "profile": {"private-call": 11111111},
                }
            ],
        },
    }

    def rejected(index):
        return {
            "id": f"P{index:02}",
            "phase": "finished",
            "parent": "P00",
            "explorationType": "innovation",
            "verdict": "invalid_candidate",
            "changedComponents": ["hidden/folder.py:Container.change"],
            "hypothesis": "比较所有候选 then leak /private/data.json",
            "evaluation": {
                "valid": False,
                "feedback": "private scoring feedback",
                "searchGuard": {
                    "failures": [
                        {
                            "name": "runs",
                            "instance": "private_case",
                            "baseline": 95,
                            "value": 97,
                            "direction": "min",
                        }
                    ],
                },
            },
        }

    return {
        "config": config,
        "study": {"algorithmMode": "full", "seconds": 5},
        "proposalContext": {
            "searchGuards": {"runs": {"direction": "min", "perInstance": [95]}},
        },
        "baseline": baseline,
        "events": [rejected(i) for i in range(1, 7)],
        "testReport": {"secret-unseen": True},
    }


def test_memory_uses_prior_valid_scope_and_never_emits_source_or_diagnostics():
    record = _record()
    record["events"][2]["scope"] = "holdout"
    start = {"id": "P06", "parent": "P00"}
    memory = summarize(record, start)
    assert memory["attemptsObserved"] == 4
    assert memory["timingObservation"]["bestAfterThreeQuarters"] == 1
    assert memory["timingObservation"]["source"] == "runnerAcceptedRouteTimestamps"
    assert memory["repeatedGuardFailures"][0]["versions"] == [
        {"id": label, "observed": 97} for label in ("P01", "P02", "P04", "P05")
    ]
    assert (
        memory["repeatedGuardFailures"][0]["modelHypothesisCategory"]
        == "broadenCandidateSearch"
    )
    assert memory["underexploredTasks"] == []
    encoded = json.dumps(memory)
    for secret in (
        "P03",
        "P06",
        "hidden/folder",
        "Container.change",
        "private_case",
        "/private",
        "leak",
        "scoring feedback",
        "secret-unseen",
        "private-call",
        "99999999",
        "11111111",
    ):
        assert secret not in encoded
    altered = deepcopy(record)
    altered["events"][5]["evaluation"]["searchGuard"]["failures"][0]["value"] = 123456
    altered["testReport"] = {"sensitive": 123}
    assert summarize(altered, start) == memory


def test_ordinary_memory_projects_guard_tradeoffs_and_evidence_of_exploration():
    record = _record()
    record.pop("study")
    for event in record["events"]:
        event["evaluation"]["searchGuard"]["failures"] = [
            {
                "name": "one_metric",
                "baseline": 95,
                "value": 97,
                "direction": "min",
            }
        ]
    record["events"][5].update(
        verdict="promoted",
        explorationType="deepen",
        evaluation={"valid": True, "score": 421, "metrics": {"one_metric": 94}},
    )
    memory = summarize(record, {"id": "P07", "parent": "P06"})
    prior = memory["repeatedGuardFailures"][0]
    assert prior == {
        "ruleIndex": 1,
        "direction": "min",
        "matchedAttempts": 5,
        "versions": ["P01", "P02", "P03", "P04", "P05"],
    }
    assert "changedComponentFingerprint" not in prior
    assert "modelHypothesisCategory" not in prior
    assert memory["latestMeasuredParentComparison"] == {
        "id": "P06",
        "comparedWith": "P00",
        "parentScore": 456,
        "candidateScore": 421,
        "direction": "min",
        "isActiveParent": True,
    }
    assert memory["underexploredTasks"] == ["combination", "independent"]
    assert memory["timingObservation"] is None


@pytest.mark.parametrize(
    "unsafe", [6, ["one"], "private_artifacts", {"arbitrary": "data"}]
)
def test_ordinary_guard_memory_never_parses_evaluator_artifacts_or_exports_metric_values(
    unsafe,
):
    record = _record()
    record.pop("study")  # Only the service can register a study.
    record["baseline"]["artifacts"] = {"instances": unsafe}
    register = record["config"]["searchGuards"]
    register["one_metric"] = "min"
    record["baseline"]["metrics"]["one_metric"] = 123456789
    for event in record["events"]:
        event["evaluation"]["artifacts"] = {"instances": unsafe}
    # A valid, author-defined constraint can still publish a non-sensitive repeat.
    for event in record["events"][:2]:
        event["evaluation"]["searchGuard"] = {
            "failures": [
                {
                    "name": "one_metric",
                    "baseline": 123456789,
                    "value": 987654321,
                    "direction": "min",
                }
            ],
        }
    record["events"][2]["evaluation"].pop("searchGuard")
    memory = summarize(record, {"id": "P07", "parent": "P00"})
    assert memory["timingObservation"] is None
    assert memory["repeatedGuardFailures"] == [
        {
            "ruleIndex": 1,
            "direction": "min",
            "matchedAttempts": 2,
            "versions": ["P01", "P02"],
        },
    ]
    encoded = json.dumps(memory)
    assert not any(
        secret in encoded for secret in ("123456789", "987654321", "private_artifacts")
    )
