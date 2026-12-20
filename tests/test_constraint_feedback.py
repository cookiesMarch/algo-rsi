import json

from algo_rsi.projects import constraint_feedback, gh_e


def circle_evaluation():
    # Grid points and radii are exactly representable in binary.
    circles = [[(x + 1) / 8, (y + 1) / 8, 1 / 16] for x in range(6) for y in range(5)]
    return {
        "artifacts": {
            "circles": circles[:26],
            "feasibility": {"checked": True},
        },
        "metrics": {"bks": 123.0},
        "feedback": "private source text",
    }


def vehicle_evaluation(vehicles, *, phase="full"):
    return {
        "artifacts": {
            "complete": True,
            "stages": [{"phase": phase}],
            "instances": [
                {
                    "name": f"private instance {index}",
                    "valid": count is not None,
                    "vehicles": count,
                    "routes": [[42]],
                }
                for index, count in enumerate(vehicles)
            ],
        },
    }


def vehicle_record():
    return {
        "study": gh_e.SPEC,
        "snapshot": gh_e.PROJECT_SHA,
        "baseline": {
            "baselineSource": gh_e.BASELINE_SOURCE,
            "valid": True,
            **vehicle_evaluation([10] * 6),
        },
    }


def test_circle_exact_tangencies_and_whitelisted_aggregates():
    result = constraint_feedback.summarize(
        {"feedbackProfile": "circle-v1"}, circle_evaluation()
    )
    assert result["status"] == "observed"
    border, pairs = result["constraints"]
    assert border["evaluated"] == 104
    assert border["minMargin"] == 1 / 16
    assert pairs["evaluated"] == 325
    assert pairs["minMargin"] == 0
    assert pairs["active"] > 0
    assert pairs["maxViolation"] == 0
    assert pairs["feasibleRate"] == 1
    public = json.dumps(result)
    for forbidden in ("circles", "coordinates", "bks", "123.0", "private"):
        assert forbidden not in public


def test_circle_active_tolerance_never_hides_overlap():
    evaluation = circle_evaluation()
    evaluation["artifacts"]["circles"][1][1] -= 1e-10
    _, pairs = constraint_feedback.summarize(
        {"feedbackProfile": "circle-v1"}, evaluation
    )["constraints"]
    assert pairs["minMargin"] < 0
    assert 0 < pairs["maxViolation"] < pairs["activeTolerance"]
    assert pairs["feasible"] < pairs["evaluated"]


def test_vehicles_are_checked_case_by_case_without_routes_or_names():
    result = constraint_feedback.summarize(
        vehicle_record(), vehicle_evaluation([9, 11, 10, 8, 10, 10])
    )
    constraint = result["constraints"][0]
    assert result["status"] == "observed"
    assert constraint["maxViolation"] == 1
    assert constraint["active"] == 3
    assert constraint["feasibleRate"] == 5 / 6
    assert constraint["cases"][1] == {"case": 2, "limit": 10, "value": 11}
    assert "private" not in json.dumps(result)
    assert "routes" not in json.dumps(result)


def test_missing_vehicle_evidence_is_partial_and_never_assumed_feasible():
    result = constraint_feedback.summarize(
        vehicle_record(), vehicle_evaluation([9, None, 10, 8, None, 10])
    )
    constraint = result["constraints"][0]
    assert result["status"] == "partial"
    assert constraint["evaluated"] == 4
    assert constraint["expected"] == 6
    assert [row["case"] for row in constraint["cases"]] == [1, 3, 4, 6]


def test_unknown_profiles_holdout_and_missing_measurements_are_not_projected():
    unknown = {"status": "unknown", "constraints": []}
    assert constraint_feedback.summarize({}, circle_evaluation()) == unknown
    assert constraint_feedback.summarize(vehicle_record(), None) == unknown
    assert (
        constraint_feedback.summarize(
            vehicle_record(), vehicle_evaluation([10] * 6, phase="holdout")
        )
        == unknown
    )
    assert (
        constraint_feedback.summarize(
            vehicle_record() | {"snapshot": "unregistered"},
            vehicle_evaluation([10] * 6),
        )
        == unknown
    )
    assert (
        constraint_feedback.summarize(
            {"feedbackProfile": "circle-v1"},
            {"artifacts": {"feasibility": {"checked": True, "passed": False}}},
        )
        == unknown
    )
