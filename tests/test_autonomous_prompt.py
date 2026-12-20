import json

from algo_rsi.projects import quality, worker


def test_independent_contract_hides_parent_and_internal_structure():
    config = {
        "entry": "solver.py:solve",
        "description": "integer input",
        "goal": "cost",
        "direction": "min",
    }
    regions = {
        "solver.py#module": "def secret_helper(): return 123\ndef solve(payload: dict) -> list[int]: return [secret_helper()]",
        "other.py#module": "class SecretState: pass",
    }
    context = {
        "id": "P03",
        "parent": "P02",
        "parentScore": 123,
        "qualitySearch": {
            "version": 5,
            "explorationType": "independent",
            "baselineScore": 9,
            "references": [{"private": 123}],
            "explorationMemory": {"marker": "secret"},
        },
    }
    readonly = {
        "input": {"structure": {"n": "int"}},
        "regions": {"solver.py#module": {"dependencies": ["secret"]}},
    }
    text = worker.prompt(config, regions, context, read_only=readonly)
    assert all(
        x not in text
        for x in (
            "secret",
            "SecretState",
            "P02",
            "123",
            "references",
            "explorationMemory",
        )
    )
    body = json.loads(text.splitlines()[-1])
    assert body["regions"] == {
        "solver.py#module": "def solve(payload: dict) -> list[int]: ...",
        "other.py#module": "",
    }
    assert body["readOnly"]["input"] == readonly["input"]
    assert body["qualitySearch"]["baselineScore"] == 9


def test_legacy_policy_is_not_upgraded_during_replay():
    strategy = {"searchMode": "adaptive"}
    assert quality.policy(strategy)["version"] == 5
    for policy in (quality.ADAPTIVE_POLICY, quality.PHASED_POLICY):
        assert quality.policy(strategy, {"qualityContext": policy}) == policy


def test_sampled_but_withheld_references_are_not_reported_as_sent():
    ref = {
        "id": "P02",
        "role": "global",
        "island": 1,
        "sourceSha256": "abc",
        "codeWithheld": True,
    }
    context = {"references": [ref], "version": 5}
    result = quality.evidence(context, "")
    assert result["referenceIds"] == [] and result["references"][0]["promptWithheld"]
    assert quality.evidence(context | {"version": 4}, "")["referenceIds"] == ["P02"]


def test_independent_solver_cannot_rely_on_an_unseen_editable_module():
    import pytest

    from algo_rsi.projects import gh_e

    original = {"algorithm.py": "def search(): pass"}
    helper = {"operators.py#module": "def run(): return 0"}
    entry = {
        "algorithm.py#module": "import operators\ndef search(): return operators.run()"
    }
    for bad in (helper, entry, {"algorithm.py#module": "def search(): pass"}):
        with pytest.raises(ValueError):
            gh_e.check_replacement(original, bad)
    gh_e.check_replacement(original, entry | helper)
