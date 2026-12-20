import json

from algo_rsi.projects import gh_e_discovery, gh_e_runner, submission_feedback


def evaluation(*rows, valid=False, phase="full", **artifacts):
    return {
        "valid": valid,
        "artifacts": {
            "complete": True,
            "stages": [{"phase": phase}],
            "instances": [*rows, *({} for _ in range(6 - len(rows)))],
            **artifacts,
        },
    }


def instance(*, valid=False, frames=(), status=None):
    return {
        "name": "private case name",
        "feedback": "private evaluator details",
        "valid": valid,
        "runtime_ns": 4_500_000_000,
        "evidence": {
            "status": status,
            "routes": gh_e_runner._encode_evidence(frames),
        },
        "observation": {"trace": [[1_250_000_000, 12934, 7], [2_500_000_000, 1278, 7]]},
        "profile": {"first_feasible_s": 0.01},
    }


def test_failed_instances_preserve_position_and_measured_reason():
    result = evaluation(
        {},
        instance(),
        instance(frames=[[123, [[1, 2]]]]),
        instance(status="timeout"),
        instance(status="format"),
        instance(valid=True),
    )
    assert gh_e_discovery.submission_evidence(result) == {
        "cases": [
            {"case": 2, "failure": "noSubmission"},
            {"case": 3, "failure": "rejectedSubmission"},
            {"case": 4, "failure": "timeout"},
            {"case": 5, "failure": "format"},
        ]
    }


def test_first_compliant_time_uses_runner_frontier_even_at_timeout():
    result = evaluation(instance(valid=True, status="timeout"), valid=True)
    assert gh_e_discovery.submission_evidence(result) == {
        "cases": [{"case": 1, "firstCompliantSeconds": 1.25}],
    }


def test_business_guard_excludes_noncompliant_trace():
    row = instance(valid=True)
    result = evaluation(
        row,
        row | {"name": "another case"},
        comparison={"vehicleBreaches": ["private case name"]},
    )
    assert gh_e_discovery.submission_evidence(result) == {
        "cases": [
            {"case": 1, "failure": "constraint"},
            {"case": 2, "firstCompliantSeconds": 1.25},
        ]
    }


def test_ignores_holdout_missing_and_invalid_evidence():
    assert gh_e_discovery.submission_evidence(None) == {}
    assert (
        gh_e_discovery.submission_evidence(evaluation(instance(), phase="holdout"))
        == {}
    )
    assert (
        gh_e_discovery.submission_evidence(
            evaluation(instance() | {"evidence": {"status": None, "routes": "invalid"}})
        )
        == {}
    )
    assert (
        gh_e_discovery.submission_evidence(
            evaluation(instance(status="timeout") | {"runtime_ns": 0})
        )
        == {}
    )
    row = instance(valid=True) | {"runtime_ns": 1}
    assert gh_e_discovery.submission_evidence(evaluation(row, valid=True)) == {}


def test_allowlist_rejects_arbitrary_text_and_non_measured_numbers():
    projected = submission_feedback.project_cases(
        [
            ("private evaluator feedback", None),
            (None, float("inf")),
            (None, True),
            (None, -1),
            (None, 6_000_000_000),
            ("memory", None),
        ],
        limit_ns=5_000_000_000,
    )
    assert json.loads(json.dumps(projected, allow_nan=False)) == {
        "cases": [{"case": 6, "failure": "memory"}],
    }


def test_mixed_failure_still_uses_the_frozen_cap_for_each_measured_sibling():
    one = instance(valid=True) | {"vehicles": 7}
    baseline = evaluation(one, one, one, valid=True)
    mixed = evaluation(instance(), one, one | {"vehicles": 8})
    assert gh_e_discovery.submission_evidence(mixed, baseline)["cases"] == [
        {"case": 1, "failure": "noSubmission"},
        {"case": 2, "firstCompliantSeconds": 1.25},
        {"case": 3, "failure": "constraint"},
    ]
