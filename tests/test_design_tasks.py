"""Exercise E3 task scheduling plus independent prompt contracts without model calls."""

import json
from collections import Counter
from hashlib import sha256

from openevolve.database import Program
from test_e_discovery import _result

from algo_rsi.projects import design_tasks, discovery, gh_e, quality, scope, worker


def test_seeded_schedule_allocates_each_batch_and_preserves_first_task():
    expected = {"deepen": 8, "innovation": 5, "combination": 3, "independent": 4}
    for seed in (0, 21, 42):
        run = [design_tasks.task_for(seed, i) for i in range(1, 41)]
        assert run[0] == "deepen"
        assert Counter(run[:20]) == Counter(run[20:]) == expected
        assert Counter(run) == {key: 2 * count for key, count in expected.items()}
    assert design_tasks.task_for(42, 3) == "independent"


def test_ordinary_independent_prompt_withholds_reference_bodies_and_safe_numeric_delta():
    config = {
        "description": "Select a feasible plan",
        "goal": "Improve score",
        "entry": "solver.py:solve",
        "direction": "max",
    }
    baseline = {"valid": True, "score": -1.6e308}
    evaluation = {"valid": True, "score": 1.6e308}
    candidate = {
        "id": "P01",
        "parent": "P00",
        "phase": "finished",
        "island": 1,
        "verdict": "promoted",
        "evaluation": evaluation,
        "explorationType": "deepen",
    }
    record = {
        "config": config,
        "strategy": {"searchMode": "adaptive", "seed": 42},
        "baseline": baseline,
        "events": [candidate],
    }
    start = {"id": "P03", "parent": "P00", "island": 1}
    regions = {"solver.py#module": "def solve(data):\n    return BODY_MARKER(data)\n"}
    reference = Program(
        id="P01",
        code=worker.pack(
            {"solver.py#module": "def solve(data):\n    return REF_MARKER(data)\n"}
        ),
    )
    context, feedback = quality.sample(record, start, regions, [("global", reference)])
    assert context["references"][0]["feedback"]["referenceMinusParent"] is None
    assert context["explorationMemory"]["taskCounts"]["deepen"] == 1
    rendered = worker.prompt(
        config,
        regions,
        {"id": start["id"], "qualitySearch": context, "feedback": feedback},
    )
    body = json.loads(rendered.splitlines()[-1])
    assert body["regions"] == {"solver.py#module": "def solve(data): ..."}
    assert "REF_MARKER" not in rendered and "BODY_MARKER" not in rendered
    assert quality.evidence(context, rendered)["explorationType"] == "independent"
    assert quality.evidence(context, rendered)["references"][0]["codeWithheld"]


def test_full_independent_prompt_preserves_interface_and_transport_authorization():
    files, cfg = gh_e._reference()
    regions = scope.preview(files, cfg) | {
        "policy.py#module": "def policy():\n    return BODY_MARKER\n"
    }
    packed = worker.pack(regions)
    reference = Program(
        id="P00",
        code=worker.pack(
            regions | {"policy.py#module": "def policy():\n    return REF_MARKER\n"}
        ),
    )
    record = {
        "config": cfg,
        "strategy": {"seed": 42, "qualitySearch": True, "searchMode": "adaptive"},
        "baseline": _result(),
        "proposalContext": gh_e.proposal_context(files, _result()),
        "events": [],
    }
    start = {"id": "P03", "parent": "P00", "island": 1}
    rendered, event, grant = discovery.sample(
        record, start, packed, [("global", reference)]
    )
    assert event["explorationType"] == "independent"
    assert event["references"][0]["codeWithheld"]
    assert "BODY_MARKER" not in rendered and "REF_MARKER" not in rendered
    assert "Authorized module signatures" in rendered
    assert "interfaces.py" in rendered and "complete replacement source" in rendered
    assert "explorationMemory" in rendered
    assert event["promptSha256"] == sha256(rendered.encode()).hexdigest()
    assert (
        discovery.authorized(
            grant | {"id": start["id"]},
            packed,
            [{"role": "user", "content": packed + "\n" + reference.code}],
        )
        == rendered
    )
