"""Generic search evidence is bounded and does not change eligibility or rankings."""

import json
from math import nextafter

from algo_rsi.projects.phase_schedule import decide
from algo_rsi.projects.search_signals import concentration, describe, structure_profile


def _record(*, score=10.0, direction="min"):
    return {
        "qualityContext": {"version": 5},
        "config": {"direction": direction},
        "baseline": {"valid": True, "score": score},
        "strategy": {"seed": 42, "iterations": 40, "seconds": 0},
        "limit": 40,
        "events": [],
    }


def _append(record, source, score, *, observation=None, coarse=False, **extra):
    index = len(record["events"]) + 1
    evaluation = {"valid": True, "score": score, "searchObservation": observation}
    record["events"].append(
        {
            "id": f"P{index:02d}",
            "phase": "finished",
            "parent": "P00" if index % 2 else "P01",
            "elapsed": 10 * index,
            "verdict": "rejected",
            "evaluation": evaluation,
            "mechanismSignals": describe(
                {"solve.py": source}, evaluation, coarse=coarse
            ),
            **extra,
        }
    )


def _decision(record, index=None):
    return decide(
        record,
        {
            "id": f"P{index or len(record['events']) + 1:02d}",
            "referenceIds": ["P00"],
        },
    )


def test_signatures_ignore_names_comments_and_numbers_but_capture_mechanism():
    left = describe({"a": "def cost(x):\n    return [x + 2]"}, None)
    assert left == describe({"b": "# comment\ndef value(y):\n    return [y + 4]"}, None)
    changed = describe({"a": "def cost(x):\n    return {x + 2}"}, None)
    assert left["representation"] != changed["representation"]
    changed = describe({"a": "def cost(x):\n    return [x - 2]"}, None)
    assert left["mechanism"] != changed["mechanism"]


def test_external_api_changes_differ_but_aliases_do_not():
    left = describe({"a": "import math as m\nreturn m.sin(a)"}, None)
    assert left == describe({"b": "import math as f\nreturn f.sin(b)"}, None)
    assert left != describe({"a": "import math as m\nreturn m.cos(a)"}, None)
    assert describe({"a": "return min(a)"}, None) != describe(
        {"a": "return max(a)"}, None
    )


def test_absent_or_invalid_evidence_does_not_invent_behavior_or_similarity():
    assert describe({}, None) == {}
    report = {
        "valid": True,
        "artifacts": {"searchObservation": {"scoreResolution": 99}},
        "searchObservation": {"behavior": {"feature": -1, "bad?": 0.2}},
    }
    assert describe({}, report) == {}
    assert describe({"a": "def broken!!!"}, report) == {}
    report["searchObservation"] = {
        "behavior": {"feature": 0.2},
        "repeatedScores": [1, 1.5],
    }
    assert describe({}, report) == {
        "behavior": {"feature": 0.2},
        "observedRepeatSpread": 0.5,
    }
    assert describe({}, report | {"valid": False}) == {}


def test_different_branches_can_converge_on_the_same_mechanism():
    run = _record()
    for index in range(4):
        _append(run, f"return sum(items) + {index}", 12 + index)
    decision = _decision(run)
    assert decision["phase"] == "breakthrough"
    assert decision["reason"] == "concentration"
    assert decision["branches"] == 2
    assert decision["weights"] == [10, 35, 15, 40]
    assert _decision(run | {"qualityContext": {"version": 4}})["phase"] == "explore"


def test_progress_and_behavior_jointly_distinguish_similar_structure():
    same_behavior = _record()
    distinct_behavior = _record()
    equal_structure = _record()
    for index, operator in enumerate(("+", "-", "*", "/")):
        source = f"return number {operator} quantity"
        _append(same_behavior, source, 12, observation={"behavior": {"timing": 0.25}})
        _append(
            distinct_behavior,
            source,
            12,
            observation={"behavior": {"timing": index / 4}},
        )
        _append(
            equal_structure,
            source.replace(operator, "+"),
            12,
            observation={"behavior": {"timing": index / 4}},
        )
    assert _decision(same_behavior)["reason"] == "concentration"
    assert _decision(distinct_behavior)["phase"] == "explore"
    assert _decision(equal_structure)["phase"] == "explore"


def test_small_objective_gains_count_until_actual_repeat_noise_masks_them():
    run = _record(score=-2, direction="max")
    micro = nextafter(-2.0, 0.0)
    _append(run, "return f()", micro, verdict="promoted")
    assert _decision(run)["reason"] == "measurable_fine_gain"
    run["baseline"]["searchObservation"] = {
        "scoreResolution": 1e-7,
        "repeatedScores": [-2, -2 + 1e-6],
    }
    assert _decision(run)["phase"] == "explore"
    _append(run, "return g()", -2 + 2e-6, verdict="promoted")
    assert _decision(run)["reason"] == "measurable_fine_gain"
    assert run["events"][0]["evaluation"]["score"] == micro
    assert run["events"][0]["verdict"] == "promoted"


def test_constraints_and_replay_only_read_completed_development_feedback():
    run = _record()
    feedback = {
        "status": "observed",
        "constraints": [
            {"minMargin": 0, "maxViolation": 0, "active": 2, "evaluated": 2},
        ],
    }
    for index, source in enumerate(
        ("return n", "return [n]", "return {n}", "return (n,)")
    ):
        _append(run, source, 11, constraintFeedback=feedback if index < 2 else {})
    expected = _decision(run)
    assert expected["reason"] == "constraint_pressure"
    _append(run, "return g()", 0, scope="holdout", verdict="promoted")
    run["holdout"] = {"best": 0}
    assert _decision(json.loads(json.dumps(run)), 5) == expected
    assert _decision(run)["stale"] == 4


def test_coarse_profile_emits_only_buckets_and_leaves_legacy_signals_unchanged():
    source = {
        "private_path.py": "import private_module\nreturn private_module.method(42)"
    }
    legacy = describe(source, None)
    assert set(legacy) == {"representation", "control", "mechanism"}
    signals = describe(source, None, coarse=True)
    profile = structure_profile(signals)
    assert profile == signals.pop("structureProfile")
    assert structure_profile(signals) == {}
    assert structure_profile({"structureProfile": profile | {"private": 2}}) == {}
    assert structure_profile({"structureProfile": profile | {"update": True}}) == {}
    assert signals == legacy
    renamed = {"other.py": "import other_module\nreturn other_module.run(357)"}
    assert describe(renamed, None, coarse=True)["structureProfile"] == profile
    assert len(profile) == 8
    assert all(type(value) is int and 0 <= value <= 4 for value in profile.values())
    assert describe(source | {"broken": "def ???"}, None, coarse=True) == {}


def test_profile_detects_stale_cross_branch_variants_after_replay():
    run = _record()
    for body in (
        "return max(values) + 2",
        "return min(values) - 3",
        "return sum(values) * 4",
        "return round(values) / 5",
    ):
        _append(run, body, 11, coarse=True)
    assert len({e["mechanismSignals"]["mechanism"] for e in run["events"]}) == 4
    assert _decision(run)["signals"]["concentration"] == "similar_structure_profile"
    expected = _decision(run)
    assert expected["reason"] == "concentration"
    assert expected["weights"] == [10, 35, 15, 40]
    assert _decision(json.loads(json.dumps(run))) == expected
    for event in run["events"]:
        event["selectionEvidence"] = {"branch": "P00"}
    assert concentration(run["events"]) is None


def test_profile_abstains_on_behavior_conflicts_and_structurally_different_code():
    run = _record()
    for index, body in enumerate(
        ("return f(x) + 1", "return f(x) - 1", "return f(x) * 2", "return f(x) / 2")
    ):
        _append(run, body, 11, coarse=True)
    assert concentration(run["events"]) == "similar_structure_profile"
    run["events"][0]["behavior"] = {"coverage": 0.25, "timing": 0.8}
    run["events"][2]["mechanismSignals"]["behavior"] = {"timing": 0.2}
    assert concentration(run["events"]) is None

    del run["events"][0]["behavior"]
    distinct = "return {i: {x: y for x in xs} for i in it if i in groups}"
    run["events"][2]["mechanismSignals"] = describe(
        {"solve.py": distinct}, None, coarse=True
    )
    assert concentration(run["events"]) is None
