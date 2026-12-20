import asyncio
import json
from hashlib import sha256

import pytest
from openevolve.database import Program
from openevolve.prompt.sampler import PromptSampler

from algo_rsi.experiment.records import save
from algo_rsi.projects import discovery, quality, worker

_KEY = "solver.py#module"
_PARENT = {_KEY: "def solve(data):\n    return data + 1\n"}
_REFERENCE = {_KEY: "def solve(data):\n    return data + 229\n"}
_UNAPPROVED = {_KEY: "def solve(data):\n    return 'UNAPPROVED_SOURCE'\n"}
_CONFIG = {
    "description": "Develop a solver.",
    "goal": "Raise the measured score.",
    "direction": "max",
    "entry": "solver.py:solve",
    "evaluator": "UNAPPROVED_EVALUATOR.py:evaluate",
    "targets": [_KEY],
    "private": "UNAPPROVED_CONFIG",
}


def _packet(directory, *, include_reference=True):
    sampler = PromptSampler(discovery.transport(directory))
    reference = {"id": "P01", "code": worker.pack(_REFERENCE)}
    sent = sampler.build_prompt(
        current_program=worker.pack(_PARENT),
        diff_based_evolution=False,
        top_programs=[{"id": "P99", "code": worker.pack(_UNAPPROVED)}]
        + ([reference] if include_reference else []),
        inspirations=[reference] if include_reference else [],
        previous_programs=[{"changes_description": "UNAPPROVED_HISTORY"}],
    )
    return [{"role": "user", "content": sent["user"]}]


def _sample(config, *, independent=False):
    reference = Program(id="P01", code=worker.pack(_REFERENCE))
    references = [("native", reference)]
    task = "independent" if independent else "deepen"
    description = {
        "version": 5,
        "explorationType": task,
        "baselineScore": 10,
        "references": [
            {
                "id": "P01",
                "role": "native",
                "island": 1,
                "sourceSha256": sha256(reference.code.encode()).hexdigest(),
                "score": 10,
            }
            | ({"codeWithheld": True} if independent else {})
        ],
        "ancestry": [{"id": "P01", "score": 10}],
    }
    return discovery.project_sample(
        config,
        _PARENT,
        references,
        {
            "id": "P02",
            "parent": "P00",
            "parentScore": 2,
            "feedback": [],
            "qualitySearch": description,
        },
        read_only={"input": {"type": "integer"}, "raw": "UNAPPROVED_READONLY"}
        if independent
        else None,
    )


@pytest.mark.parametrize("numeric", [False, True])
def test_project_worker_renders_approved_native_transport(tmp_path, numeric):
    config = _CONFIG | (
        {
            "environment": {
                "protocol": "uv-numeric-v1",
                "dependencies": ["numpy", "scipy"],
                "solverSeconds": 200,
            }
        }
        if numeric
        else {}
    )
    expected, projected, grant = _sample(config)
    assert "prompt" not in grant
    assert "return data + 229" not in json.dumps(grant)
    assert "UNAPPROVED_CONFIG" not in json.dumps(grant)
    assert quality.evidence(projected, expected)["referenceIds"] == ["P01"]

    path = tmp_path / "P02"
    path.mkdir()
    save(tmp_path / "development.json", {"solver.py": _PARENT[_KEY]})
    save(
        tmp_path / "grant.json",
        grant
        | {
            "config": config,
            "id": "P02",
            "parentSources": {},
            "seen": [],
            "reserved": 0,
        },
    )
    captured = []

    class LocalProvider:
        def request(self, prompt, decode):
            captured.append(prompt)
            return {"status": "invalid_response", "response": None}

    client = worker.Client(config, folder=tmp_path, agent=LocalProvider())
    # The preliminary transport includes an unapproved leader and places the
    # approved inspiration in the leaders section through native deduplication.
    with pytest.raises(ValueError, match="stale_inspirations"):
        asyncio.run(
            client.generate_with_context("", _packet(tmp_path, include_reference=False))
        )
    assert captured == [] and not (path / "started.json").exists()
    asyncio.run(client.generate_with_context("", _packet(tmp_path)))
    assert captured == [expected]
    payload = json.loads(captured[0].splitlines()[-1])
    assert payload["regions"] == _PARENT
    assert payload["qualitySearch"]["ancestry"] == [{"id": "P01", "score": 10}]
    assert payload["qualitySearch"]["references"] == projected["references"]
    assert "return data + 229" in captured[0] and "UNAPPROVED" not in captured[0]
    assert ("finish within 200 wall seconds" in captured[0]) == numeric
    assert (path / "started.json").is_file() and (path / "receipt.json").is_file()


def test_project_native_sampler_keeps_independent_sources_out_of_stdin(tmp_path):
    expected, projected, grant = _sample(_CONFIG, independent=True)
    assert not quality.evidence(projected, expected)["referenceIds"]
    assert expected == discovery.authorized(
        grant | {"id": "P02"}, worker.pack(_PARENT), _packet(tmp_path)
    )
    assert expected == discovery.authorized(
        grant | {"id": "P02"},
        worker.pack(_PARENT),
        _packet(tmp_path, include_reference=False),
    )
    payload = json.loads(expected.splitlines()[-1])
    assert payload["regions"] == {_KEY: "def solve(data): ..."}
    assert payload["readOnly"] == {"input": {"type": "integer"}}
    assert not {"references", "ancestry"}.intersection(payload["qualitySearch"])
    assert "return data" not in expected and "UNAPPROVED" not in expected
