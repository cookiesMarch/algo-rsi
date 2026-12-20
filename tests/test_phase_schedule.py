"""Task allocation is a replayable hint. It never changes eligibility or a stop limit."""

import json
from copy import deepcopy

import pytest

from algo_rsi.projects.phase_schedule import decide


def record(direction="min", score=100):
    return {
        "config": {"direction": direction},
        "baseline": {"valid": True, "score": score},
        "strategy": {"seed": 42, "iterations": 40, "seconds": 0},
        "limit": 40,
        "events": [],
    }


def append(run, score=None, *, verdict="promoted", task="innovation", **kwargs):
    n = len(run["events"]) + 1
    run["events"].append(
        {
            "id": f"P{n:02d}",
            "phase": "finished",
            "parent": f"P{n - 1:02d}",
            "elapsed": 10 * n,
            "verdict": verdict,
            "explorationType": task,
            "evaluation": {"score": score, "valid": True}
            if score is not None
            else None,
            **kwargs,
        }
    )


def next_step(run):
    return decide(
        run, {"id": f"P{len(run['events']) + 1:02d}", "referenceIds": ["P00"]}
    )


@pytest.mark.parametrize(
    "direction,original,better",
    [
        ("min", 100, 90),
        ("min", -10, -11),
        ("max", -10, -9),
        ("max", 0, 1),
        ("min", 0, -1),
    ],
)
def test_stagnation_is_reversible_and_ignores_numerical_noise(
    direction, original, better
):
    run = record(direction, original)
    assert next_step(run)["phase"] == "explore"
    append(run, better)
    assert next_step(run)["phase"] == "deepen"
    for i in range(6):
        append(run, better + (better - original) * 1e-12 * i)
    assert next_step(run)["phase"] == "breakthrough"
    assert next_step(run)["reason"] == "stall"
    append(run, better * 2 - original)
    assert next_step(run)["phase"] == "deepen"
    assert next_step(run)["stale"] == 0


def test_does_not_treat_a_parent_improvement_as_global_progress():
    run = record()
    append(run, 80)
    for score in range(120, 90, -5):
        append(run, score, verdict="rejected")
    assert next_step(run)["stale"] == 6
    assert next_step(run)["weights"] == [15, 30, 20, 35]


@pytest.mark.parametrize(
    "extra",
    [
        {"selectionEvidence": {"branch": "P01"}},
        {"changedComponents": ["x.py:solve"]},
        {"behavior": {"early": 0.21, "late": 0.6}},
    ],
)
def test_low_diversity_accelerates_breakthrough(extra):
    run = record()
    for i in range(4):
        append(run, 105 + i, verdict="rejected", **extra)
    decision = next_step(run)
    assert decision["phase"] == "breakthrough"
    assert decision["reason"] == "concentration"


def test_repeated_task_failures_are_discounted_but_do_not_permanently_exclude_it():
    run = record()
    for verdict in ["duplicate", "invalid_candidate", "invalid_response"]:
        append(run, verdict=verdict, task="independent")
    decision = next_step(run)
    assert decision["reason"] == "failures"
    assert 0 < decision["weights"][3] < 35
    assert sum(decision["weights"]) == 100
    for score in range(99, 93, -1):
        append(run, score, task="independent")
    assert next_step(run)["weights"] == [50, 20, 20, 10]


@pytest.mark.parametrize(
    "limit,iterations,seconds,expected",
    [(5, 40, 0, 1), (40, 5, 0, 2), (40, 40, 61, 2), (40, 40, 42, 1)],
)
def test_finite_horizon_counts_failed_attempts_for_calls_and_time_only(
    limit, iterations, seconds, expected
):
    run = record()
    run.update(limit=limit)
    run["strategy"].update(iterations=iterations, seconds=seconds)
    append(run, verdict="duplicate")
    for score in (95, 90, 85):
        append(run, score)
    decision = next_step(run)
    assert decision["phase"] == "refine"
    assert decision["remaining"] == expected
    assert decision["weights"] == [70, 10, 15, 5]


def test_preview_and_replay_are_prefix_only_and_no_references_means_no_combination():
    run = record()
    preview = decide({k: v for k, v in run.items() if k != "events"}, {"id": "P01"})
    append(run, 90)
    start = {"id": "P02"}
    expected = decide(run, start)
    append(run, 60)
    run.update(best="P02", elapsed=9999, holdout={"score": 12345})
    frozen = deepcopy(run)
    assert decide(run, {"id": "P01"}) == preview
    assert decide(json.loads(json.dumps(run)), start) == expected
    assert frozen == run
    for seed in range(100):
        run["strategy"]["seed"] = seed
        choice = decide(run, start)
        assert choice["weights"][2] == 0 and sum(choice["weights"]) == 100
        assert choice["task"] != "combination"


def test_non_development_or_partial_results_cannot_drive_a_gain():
    run = record() | {"study": {"workers": 2}}
    for extra in [{"scope": "holdout"}, {"phase": "started"}, {"id": "P99"}]:
        append(run, 10, **extra)
    append(
        run, evaluation={"score": 20, "valid": True, "artifacts": {"complete": False}}
    )
    append(run, evaluation={"score": 30, "valid": False})
    assert next_step(run)["phase"] != "deepen"


def test_breakthrough_does_not_flicker_when_failures_leave_recent_window():
    run = record()
    append(run, 90)
    for verdict in ("duplicate", "rejected", "invalid_candidate", "tie"):
        append(run, 100 if verdict == "rejected" else 90, verdict=verdict)
    assert next_step(run)["reason"] == "failures"
    append(run, 96, verdict="rejected")
    assert next_step(run)["phase"] == "breakthrough"
    append(run, 85)
    assert next_step(run)["reason"] == "recent_gain"


def test_late_stall_has_room_for_a_breakthrough_before_final_refinement():
    run = record()
    run["strategy"]["seconds"] = 280
    for score in range(99, 80, -1):
        append(run, score)
    for _ in range(5):
        append(run, 110, verdict="rejected")
    assert next_step(run)["remaining"] == 4
    assert next_step(run)["phase"] == "breakthrough"
    for _ in range(2):
        append(run, 110, verdict="rejected")
    assert next_step(run)["phase"] == "refine"


@pytest.mark.parametrize("complete", [False, "some local artifact"])
def test_ordinary_artifacts_are_not_registered_stage_evidence(complete):
    run = record()
    run["strategy"]["iterations"] = 10
    for score in (90, 80, 70):
        append(
            run,
            evaluation={
                "score": score,
                "valid": True,
                "artifacts": {"complete": complete},
            },
        )
    ordinary = next_step(run)
    assert ordinary["phase"] == "deepen"
    assert ordinary["failures"] == 0 and ordinary["remaining"] == 7
    assert ordinary["weights"] == [50, 20, 20, 10]

    partial = next_step(run | {"study": {"workers": 2}})
    assert partial["reason"] == "failures"
    assert partial["failures"] == 3 and partial["remaining"] == 10
    assert partial["weights"][1] < 30


def test_long_turn_reserves_full_final_admission_only_for_registered_tasks():
    run = record()
    run["strategy"]["seconds"] = 370
    append(run, 90, elapsed=50)
    assert next_step(run)["remaining"] == 6
    run["config"]["environment"] = {"solverSeconds": 200}
    assert next_step(run)["remaining"] == 1
    assert next_step(run)["phase"] == "refine"
    run["strategy"]["seconds"] = 460
    assert next_step(run)["remaining"] == 3
    assert next_step(run)["phase"] == "deepen"
    run["events"] = []
    assert next_step(run)["remaining"] == 1
    run["strategy"]["seconds"] = 300
    assert next_step(run)["remaining"] == 0
    run["strategy"]["seconds"] = 0
    assert next_step(run)["remaining"] == 40
