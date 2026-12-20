"""Keep research memory local while binding them to actual development evidence."""

from algo_rsi.projects import technical


def test_local_report_preserves_prompt_with_memory_and_failure(monkeypatch):
    monkeypatch.setattr(
        technical.history,
        "select",
        lambda _folder, _record, version: {
            "sources": {"algorithm.py": f"def solve(data):\n    return '{version}'\n"}
        },
    )
    baseline = {"valid": True, "score": 10}
    winner = {
        "id": "P01",
        "parent": "P00",
        "phase": "finished",
        "hasVersion": True,
        "evaluation": {"valid": True, "score": 8},
    }
    failure = {
        "id": "P02",
        "parent": "P01",
        "phase": "finished",
        "evaluation": {"valid": False},
    }
    record = {
        "mode": "codex",
        "status": "completed",
        "completedAt": "time",
        "study": {"algorithmMode": "full"},
        "config": {"targets": ["algorithm.py#module"], "direction": "min"},
        "best": "P01",
        "baseline": baseline,
        "events": [winner, failure],
    }
    legacy = technical.build(None, record)
    assert "localResearch" not in legacy
    proposal = {
        "claim": {
            "observation": "LOCAL_OBSERVATION",
            "mechanism": "LOCAL_MECHANISM",
            "expected": "LOCAL_EXPECTED",
        },
        "observation": {"valid": True},
    }
    misstep = {
        "claim": {"mechanism": "LOCAL_REJECTED_MECHANISM"},
        "observation": {"valid": False},
    }
    researched = technical.build(
        None,
        record
        | {
            "events": [winner | {"research": proposal}, failure | {"research": misstep}]
        },
    )
    assert technical.prompt(researched) == technical.prompt(legacy)
    report = technical.local(researched)
    followup, failure_report = report["recommendations"][:2]
    assert followup["versions"] == ["P01"]
    assert "LOCAL_MECHANISM" in followup["mechanism"]
    assert failure_report["versions"] == ["P02"]
    assert "未获得可比" in failure_report["basis"]
    assert [row["versions"] for row in report["stages"]] == [["P01"]]
