import json

import pytest

from algo_rsi.experiment.records import digest
from algo_rsi.projects import technical
from algo_rsi.rules import RuleError


@pytest.fixture
def terminal(tmp_path):
    def store(label, source):
        version = {
            "sources": {"algorithm.py": source},
            "diff": "PRIVATE_DIFF",
            "receipt": {"prompt": "PRIVATE_RECEIPT"},
            "sha": "unused",
        }
        (tmp_path / f"{label}.json").write_text(json.dumps(version))
        return digest(version)

    baseline = "def solve(data):\n    return sorted(data)[:2]\n"
    first = "def solve(data):\n    return min(data)\n"
    winner = "def solve(data):\n    return max(data)\n"
    initial = store("P00", baseline)
    result = {
        "score": 3,
        "valid": True,
        "feedback": "PRIVATE_FEEDBACK",
        "artifacts": {
            "instances": [
                {
                    "name": "PRIVATE_CASE_NAME",
                    "routes": "PRIVATE_ROUTES",
                    "profile": {"iterations": "UNTRUSTED_DIAGNOSTIC"},
                    "observation": {
                        "trace": [[100_000_000, 3, 1], [200_000_000, 2, 1]]
                    },
                    "valid": True,
                    "distance": 2,
                    "vehicles": 1,
                }
            ]
        },
    }
    return tmp_path, {
        "mode": "codex",
        "status": "completed",
        "completedAt": "timestamp",
        "best": "P02",
        "initial": initial,
        "testReport": {"score": "PRIVATE_TEST_SCORE"},
        "snapshot": "PRIVATE_SNAPSHOT",
        "study": {"algorithmMode": "full", "seconds": 5},
        "config": {
            "targets": ["algorithm.py#module"],
            "evaluator": "judge.py:evaluate",
            "direction": "min",
        },
        "baseline": result,
        "events": [
            {
                "id": label,
                "parent": parent,
                "phase": "finished",
                "hasVersion": True,
                "detailHash": store(label, source),
                "reason": "PRIVATE_MESSAGE",
                "evaluation": result | {"score": score},
            }
            for label, parent, source, score in (
                ("P01", "P00", first, 4),
                ("P02", "P01", winner, 2),
            )
        ],
    }


def test_technical_prompt_projects_only_source_and_development_evidence(terminal):
    folder, record = terminal
    facts = technical.build(folder, record)
    text = technical.prompt(facts)
    assert "PRIVATE_" not in text and "UNTRUSTED_DIAGNOSTIC" not in text
    assert "judge.py" not in text
    assert "return sorted(data)[:2]" in text
    assert "return max(data)" in text
    assert facts["baseline"]["developmentCases"][0]["lastImprovementSeconds"] == 0.2


def test_technical_local_includes_regression_and_rejects_unverified_model_output(
    terminal,
):
    facts = technical.build(*terminal)
    report = technical.local(facts)
    assert [stage["versions"] for stage in report["stages"]] == [["P01"], ["P02"]]
    assert "退化" in report["stages"][0]["tradeoff"]
    text = json.dumps(report)
    assert technical.decode(f"```json\n{text}\n```", facts) == report
    report["stages"][0]["versions"] = ["P00"]
    with pytest.raises(RuleError, match="版本"):
        technical.decode(json.dumps(report), facts)


def test_no_winner_and_guarded_evaluator_paths(terminal):
    folder, record = terminal
    facts = technical.build(folder, record | {"best": "P00"})
    report = technical.local(facts)
    assert report["stages"] == []
    assert technical.decode(json.dumps(report), facts) == report
    record["config"]["targets"].append("judge.py#module")
    with pytest.raises(RuleError, match="允许"):
        technical.build(folder, record)


@pytest.mark.parametrize(
    "diff",
    [
        (
            "+    if (self.vehicle_cap is not None and len(current) > self.vehicle_cap\n"
            "+            and len(trial) <= self.vehicle_cap):\n"
            "+        accepted = False"
        ),
        (
            "+    payload = cache.get(i)\n"
            "+    for i, payload in other.items():\n"
            "+        if delta >= 0:\n"
            "+            continue"
        ),
        "-    data.sort()\n+    if len(other) > 2:\n+        return",
    ],
)
def test_mechanism_requires_actual_control_flow(diff):
    assert technical._mechanisms(diff) is None


@pytest.mark.parametrize(
    "claim",
    [
        "来自P999分支",
        "独立测试集下降到 300.0",
        "开发改善 7.3％",
        "最终推荐P02",
        "独立复评距离为 0，推荐 P00",
        "独立复评距离为 0",
        "推荐 P00",
        "P02 的开发总距离是 250000。独立测试表现优异，车辆数全部下降。建议采用P02作为正式结果。",
        "独立测试集以更短距离完成了全部配送。",
        "最终交付 P00",
        "开发集距离 123456.9",
        "建议采用P02作为正式结果。",
    ],
)
def test_technical_model_cannot_supplement_authoritative_outcomes(terminal, claim):
    facts = technical.build(*terminal)
    report = technical.local(facts)
    report["summary"] = claim
    with pytest.raises(RuleError, match="文案"):
        technical.decode(json.dumps(report), facts)


def test_prospective_holdout_validation_remains_available(terminal):
    facts = technical.build(*terminal)
    report = technical.local(facts)
    report["recommendations"][0]["validation"] = (
        "以P02为候选，在独立测试集上验证稳健性。"
    )
    assert technical.decode(json.dumps(report), facts) == report

    report["recommendations"][0]["validation"] = "独立测试集以更短距离完成了全部配送。"
    with pytest.raises(RuleError, match="文案"):
        technical.decode(json.dumps(report), facts)


def test_technical_numeric_algorithm_names_remain_available(terminal):
    facts = technical.build(*terminal)
    report = technical.local(facts)
    report["summary"] = "以 Top-2 维护插入候选，并引入 2-opt 局部搜索。"
    assert technical.decode(json.dumps(report), facts) == report
