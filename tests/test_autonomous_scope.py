"""Check exactly what the provider receives for registered full-code proposals."""

import asyncio
import json

import pytest
from openevolve.database import Program
from test_e_discovery import _result

from algo_rsi.projects import discovery, gh_e, quality, scope, worker


@pytest.mark.parametrize("task", ["independent", "combination", "deepen"])
def test_autonomous_scope_at_provider_boundary(tmp_path, monkeypatch, task):
    files, config = gh_e._reference()
    regions = scope.preview(files, config)
    regions["policy.py#module"] += "\n\ndef PARENT_ONLY(x): return x\n"
    parent = worker.pack(regions)
    reference = Program(
        id="P00:2",
        code=worker.pack(regions | {"policy.py#module": "def REF_ONLY(): return 42\n"}),
    )
    monkeypatch.setattr(quality, "design_task", lambda *args: task)
    monkeypatch.setattr(
        quality,
        "research_feedback",
        lambda *_: {"constraintSlack": 0.1},
        raising=False,
    )
    baseline = _result()
    record = {
        "strategy": {"seed": 42, "searchMode": "adaptive", "qualitySearch": True},
        "qualityContext": {"version": 5},
        "researchPolicy": 1,
        "sourcePolicy": "project-budget-v1",
        "proposalContext": gh_e.proposal_context(files, baseline),
        "baseline": baseline,
        "config": config,
        "events": [
            {
                "id": "P01",
                "parent": "P00",
                "phase": "finished",
                "evaluation": baseline,
                "hypothesis": "HISTORY_ONLY",
                "hasVersion": True,
                "research": {
                    "claim": {
                        "observation": "DIRECTION_ONLY",
                        "mechanism": "REASON_ONLY",
                        "expected": "better",
                    },
                    "observation": {"valid": True, "score": 60, "verdict": "tie"},
                },
                "verdict": "tie",
                "explorationType": "deepen",
                "island": 1,
            },
        ],
    }
    start = {"id": "P02", "parent": "P01", "island": 3}
    text, details, grant = discovery.sample(
        record, start, parent, [("global", reference)]
    )
    grant.update(id="P02", nativeFull=True, config=config)
    monkeypatch.setattr(
        worker,
        "context",
        lambda _: (grant, scope.apply(files, config, regions), files),
    )
    (tmp_path / "P02").mkdir()
    outbound = []

    class Provider:
        def request(self, prompt, decode):
            outbound.append(prompt)
            return {"status": "fixture"}

    asyncio.run(
        worker.Client(None, folder=tmp_path, agent=Provider()).generate_with_context(
            None, [{"role": "user", "content": parent + "\n" + reference.code}]
        )
    )
    assert outbound == [text]
    assert details["promptVersion"] == 6
    assert "islandFocus" not in details
    assert all(
        token not in text
        for token in (
            "island focus",
            "islandFocus",
            "破坏修复与自适应选择",
            "RAW_DATA",
            "SECRET_ROUTES",
            "judge.py",
            "test.json",
            "baselineProfileTotals",
        )
    )
    assert all(
        token in text
        for token in (
            "algorithm.search(parsed, publish, elapsed, seed, vehicle_cap)",
            "built-in list [head, coords, windows, demands]",
            "dict[str, str]",
            "list[list[int]]",
            "algorithm.py#module",
            "publish(routes)",
            "elapsed()",
            "vehicle_cap",
            '"baselineDistance":60',
            "allowedImports",
        )
    )
    body = json.loads(
        text.split("Task and anonymized development evidence\n")[1].splitlines()[0]
    )
    if task == "independent":
        assert body["researchContext"] == {"memories": []}
        assert "DIRECTION_ONLY" not in text and "REASON_ONLY" not in text
        assert details["references"][0]["codeWithheld"] is True
        assert details["references"][0]["promptWithheld"] is True
        assert body["baselineCases"][0] == {"case": 1, "distance": 10, "vehicleCap": 1}
        assert '"changes" (a map' in text and '"edits"' not in text
        assert all(
            token not in text
            for token in (
                "ALNS",
                "destroy",
                "repair",
                "interfaces.py",
                "PARENT_ONLY",
                "REF_ONLY",
                "HISTORY_ONLY",
                "parentCases",
                "caseComparison",
                "developmentEvidence",
                "explorationMemory",
            )
        )
    else:
        assert (
            body["researchContext"]["memories"][0]["claim"]["observation"]
            == "DIRECTION_ONLY"
        )
        assert body["researchContext"]["memories"][0]["observation"]["score"] == 60
        assert body["developmentEvidence"] == {"constraintSlack": 0.1}
        assert all(
            token in text for token in ("PARENT_ONLY", "REF_ONLY", "HISTORY_ONLY")
        )
