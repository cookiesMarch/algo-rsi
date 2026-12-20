import copy
import json
import sys

import pytest

from algo_rsi.projects import history, recheck, selftest

VRP = "32a8ed3cee64408787c85da44c5f2b09"


@pytest.fixture
def archived():
    folder = history.BUNDLED / VRP
    record = history.load(folder)
    return history.snapshot(folder, record), record


def test_real_walkthrough_routes_and_separate_frozen_review(archived):
    files, record = archived
    cfg = record["config"]
    report = recheck.development(
        files | {cfg["test"]: "Do not load"}, cfg, record["baseline"], record["events"]
    )
    assert set(report) == {f"P{i:02d}" for i in range(11)}
    assert all(row["passed"] for row in report.values())
    assert report["P08"]["source"] == "独立路线复核"
    assert set(report["P08"]["checks"]) == {
        "路线格式",
        "客户唯一覆盖",
        "车辆容量",
        "服务开始时间窗",
        "按时回仓",
    }

    # This holdout was already opened for the frozen P08. Recheck the recorded
    # artifacts here while keeping the product projection on development data.
    assert record["frozen"] == "P08"
    candidate = record["testReport"]["candidate"]
    data = recheck._instance(files[cfg["test"]])
    assert candidate["score"] == 144
    report = recheck._route_result(data, candidate, cfg["evaluator"].partition(":")[0])
    assert report["passed"]


def test_unknown_judge_and_incomplete_or_bad_evidence(archived):
    files, record = archived
    cfg = record["config"]
    baseline = record["baseline"]
    for edited in [
        files | {"judge.py": files["judge.py"] + "\n# different source\n"},
        files | {cfg["development"]: "malformed"},
        files | {cfg["development"]: '{"customers": []}'},
    ]:
        assert not recheck.development(edited, cfg, baseline, [])
    assert not recheck.development(files, cfg, baseline | {"artifacts": {}}, [])
    assert not recheck.development(files, cfg, baseline | {"score": 160}, [])
    assert not recheck.development(
        files,
        cfg,
        baseline | {"valid": False, "score": None, "feedback": "运行错误"},
        [],
    )
    assert recheck.development(
        files,
        cfg,
        baseline | {"valid": False, "score": None, "feedback": "车辆超载。"},
        [],
    )["P00"] == {
        "passed": False,
        "source": "judge.py",
        "checks": ["车辆容量"],
        "reason": "车辆超载。",
    }


@pytest.mark.parametrize(
    ("routes", "reason"),
    [
        ([], "请返回非空路线列表。"),
        ([[]], "每车至少访问一位客户。"),
        ([[0, False]], "客户编号重复或越界。"),
        ([[0, 0]], "客户编号重复或越界。"),
        ([[0, 1, 3], [2, 4]], "存在漏送客户。"),
        ([[0, 1], [2, 3, 4, 5]], "车辆超载。"),
        ([[0], [1, 2, 3, 4, 5]], "未在时间窗内开始服务。"),
    ],
)
def test_independent_replay_rejects_invalid_routes(archived, routes, reason):
    files, record = archived
    baseline = copy.deepcopy(record["baseline"])
    baseline["artifacts"]["routes"] = routes
    evidence = recheck.development(files, record["config"], baseline, [])
    assert not evidence["P00"]["passed"]
    assert evidence["P00"]["reason"] == reason


@pytest.mark.skipif(sys.platform != "darwin", reason="macOS project runner required")
def test_suggested_examples_match_actual_judge_rejections(archived):
    files, record = archived
    cfg = record["config"]
    examples = recheck.examples(files, cfg)
    report = selftest.run(files, cfg, examples)
    assert report["status"] == "passed"
    assert report["rows"][0]["score"] == 158
    assert [row["feedback"] for row in report["rows"][1:]] == [
        "存在漏送客户。",
        "客户编号重复或越界。",
        "车辆超载。",
        "未在时间窗内开始服务。",
        "每车至少访问一位客户。",
    ]

    # On the bundled data a timely last service plus the depot leg always
    # finishes before the deadline, so use tighter data for the return probe.
    data = json.loads(files[cfg["development"]])
    data["return_by"] = 20
    changed = files | {cfg["development"]: json.dumps(data)}
    assert not recheck.examples(changed, cfg)
    fixtures = [{"name": "回仓超时", "outputs": [[[0, 1, 3]]], "score": None}]
    report = selftest.run(changed, cfg, fixtures)
    assert report["rows"][0]["status"] == "passed"
    assert report["rows"][0]["feedback"] == "回仓超时。"
    result = recheck.development(changed, cfg, record["baseline"], [])
    assert result["P00"]["reason"] == "回仓超时。"
