"""Exact grant boundaries for post-sampling feedback."""

import json

import pytest

from algo_rsi.projects import directions, dispatch_feedback


def event(n, *, island=1, verdict="promoted"):
    return {
        "id": f"P{n:02d}",
        "phase": "finished",
        "commitOrder": n,
        "parent": "P00" if n == 1 else "P01",
        "selectionEvidence": {"branch": "P01"},
        "island": island,
        "verdict": verdict,
        "evaluation": {"valid": verdict == "promoted", "score": n, "private": "HIDDEN"},
        "mechanismSignals": {"control": str(n)},
    }


def read(label):
    return {"solver.py#module": f"def solve(x): return x + {int(label[1:])}"}


START = {
    "id": "P04",
    "island": 1,
    "parent": "P02",
    "selectionEvidence": {"branch": "P01", "sampledAfter": 3},
}


def projected(events, start=START, **fields):
    record = {
        "dispatchPolicy": 1,
        "qualityContext": {"referenceLimit": 4},
        "events": events,
        **fields,
    }
    return directions.context(record, start, read_regions=read)


def test_same_root_changed_control_and_cross_island_freshness():
    events = [event(i) for i in range(1, 4)]
    extra = projected(events)
    patch = extra["developmentPatch"]
    assert not patch["afterSampling"] and patch["parent"] == "P01"
    assert patch["score"] == 3 and patch["id"] == "P03"
    assert "return x + 3" in json.dumps(patch)
    assert "HIDDEN" not in json.dumps(extra)
    assert "return x" not in json.dumps(dispatch_feedback.audit(extra))
    events[-1]["mechanismSignals"] = events[1]["mechanismSignals"]
    assert projected(events) == {"memories": []}
    events[-1]["island"] = 2
    assert projected(events)["developmentPatch"]["id"] == "P03"
    events.append(event(4, verdict="rejected") | dispatch_feedback.audit(extra))
    assert projected(events, START | {"id": "P05"}) == {"memories": []}


@pytest.mark.parametrize(
    "change",
    [
        {"parent": "P03"},
        {"referenceIds": ["P03"]},
        {"explorationType": "independent"},
    ],
)
def test_dispatch_deduplicates_and_obeys_reference_and_independence_limits(change):
    assert projected([event(i) for i in range(1, 4)], START | change) == {
        "memories": []
    }


def test_no_failed_or_invisible_sources_and_no_raw_feedback():
    events = [
        event(1, verdict="invalid_candidate")
        | {
            "submissionEvidence": {
                "cases": [
                    {"case": 3, "failure": "noSubmission", "name": "HIDDEN"},
                    {"case": 1, "firstCompliantSeconds": 0.45, "routes": "HIDDEN"},
                    {"case": 2, "failure": "HIDDEN"},
                ]
            }
        },
        event(2) | {"scope": "holdout"},
        event(3) | {"phase": "started"},
        event(4),
    ]
    assert projected(events) == {
        "memories": [],
        "submissionHistory": {
            "versions": ["P01"],
            "failures": [{"case": 3, "reason": "noSubmission", "count": 1}],
            "recentFirstCompliant": [{"id": "P01", "case": 1, "seconds": 0.45}],
        },
    }
    assert projected(events, dispatchPolicy=None) == {"memories": []}
    assert projected(events, START | {"explorationType": "independent"}) == {
        "memories": []
    }


def test_full_prefetch_cannot_displace_dispatch_improvement():
    sampled = ["P04", "P05", "P06", "P07"]
    start = START | {
        "id": "P08",
        "referenceIds": sampled,
        "selectionEvidence": {"sampledAfter": 2},
    }
    projected_refs = list(sampled)
    context = projected([event(i) for i in range(1, 4)], start)
    dispatch_feedback.reserve(context, projected_refs, 4)
    assert context["developmentPatch"]["afterSampling"]
    assert projected_refs == sampled[:3]
    assert context["developmentPatch"]["id"] == "P03"
    assert len(start["referenceIds"]) == 4
