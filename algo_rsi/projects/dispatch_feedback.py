"""Refresh evidence at dispatch without changing OpenEvolve's sampled parents."""

from collections import Counter

from . import mechanisms
from .exploration_memory import _number, _prefix
from .submission_feedback import _FAILURES


def supplement(record, start, read_regions):
    """Called only for a non-independent request, on its completed journal prefix."""
    recent = _prefix(record, int(start["id"][1:]))
    result = _submissions(recent)
    winner = next((e for e in reversed(recent) if e["verdict"] == "promoted"), None)
    if not winner or (winner.get("evaluation") or {}).get("valid") is not True:
        return result
    label = winner["id"]
    references = start.get("referenceIds", [])
    limit = record["qualityContext"]["referenceLimit"]
    if label in (start["parent"], *references) or not limit:
        return result
    # Once per destination island and improvement. A native reference may
    # contain only a truncated diff against a distant parent, not this patch.
    if any(
        e["island"] == start["island"]
        and (e.get("dispatchReference", {}).get("id") == label or e["parent"] == label)
        and e.get("explorationType") != "independent"
        for e in recent
    ):
        return result
    newer = winner["commitOrder"] > start["selectionEvidence"]["sampledAfter"]
    if not newer and winner["island"] == start["island"]:
        # The first child of the baseline is a lineage marker, not a
        # mechanism. Even siblings can have different control flow or behavior.
        parent = next((e for e in recent if e["id"] == start["parent"]), {})
        a, b = (e.get("mechanismSignals", {}) for e in (parent, winner))
        if not any(
            key in a and key in b and a[key] != b[key]
            for key in ("mechanism", "representation", "control", "behavior")
        ):
            return result
    before, after = read_regions(winner["parent"]), read_regions(label)
    patch = mechanisms.compare(before, after)
    if patch["mechanisms"]:
        result["developmentPatch"] = {
            "id": label,
            "parent": winner["parent"],
            "island": winner["island"],
            "commitOrder": winner["commitOrder"],
            "afterSampling": newer,
            "score": winner["evaluation"]["score"],
            **patch,
        }
    return result


def reserve(context, references, limit):
    """Preserve the native sample in selectionEvidence, cap what actually travels."""
    if "developmentPatch" in context:
        del references[max(0, limit - 1) :]


def audit(context):
    patch = context.get("developmentPatch")
    if not patch:
        return {}
    return {
        "dispatchReference": {
            key: patch[key]
            for key in ("id", "parent", "island", "commitOrder", "afterSampling")
        }
        | mechanisms.evidence(patch)
    }


def _submissions(events):
    failures = Counter()
    times = []
    for event in reversed(events[-12:]):
        cases = event.get("submissionEvidence", {}).get("cases", [])
        for row in cases:
            index = row.get("case")
            if type(index) is not int or not 1 <= index <= 1000:
                continue
            reason = row.get("failure")
            seconds = row.get("firstCompliantSeconds")
            if isinstance(reason, str) and reason in _FAILURES:
                failures[index, reason] += 1
            elif _number(seconds) and seconds >= 0 and len(times) < 8:
                times.append({"id": event["id"], "case": index, "seconds": seconds})
    if not times and not failures:
        return {}
    return {
        "submissionHistory": {
            "versions": [e["id"] for e in events[-12:]],
            "failures": [
                {"case": idx, "reason": reason, "count": n}
                for (idx, reason), n in failures.most_common(8)
            ],
            "recentFirstCompliant": times,
        }
    }
