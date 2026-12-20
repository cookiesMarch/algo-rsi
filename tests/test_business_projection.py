import json
from pathlib import Path

import pytest
from test_e_discovery import _result

from algo_rsi.projects import business, discovery, gh_e, quality, scope, worker


@pytest.mark.parametrize("task", ["independent", "deepen"])
def test_public_contract_reaches_both_samplers(monkeypatch, task):
    files = scope.directory(Path("examples/try-circle"))
    cfg = scope.inspect(files)["config"]
    regions = scope.preview(files, cfg)
    view = business.project(files, cfg)
    assert "solve" not in view["description"]
    cfg["environment"] = {
        "protocol": "uv-numeric-v1",
        "dependencies": ["numpy==2.5.5"],
        "solverSeconds": 200,
    }
    context = {
        "id": "P01",
        "qualitySearch": {"version": 5, "explorationType": task, "references": []},
    }
    prompt, _, grant = discovery.project_sample(
        business.prompt_config(cfg, {"business": view}),
        regions,
        [],
        context,
        read_only={"input": {"n": "int"}},
    )
    msg = [{"role": "user", "content": worker.pack(regions)}]
    assert prompt == discovery.authorized(
        dict(grant, id="P01"), worker.pack(regions), msg
    )
    for text in (
        "[x,y,r]",
        "允许相切",
        "n: int",
        "禁止现成优化器",
        "numpy==2.5.5",
        "200 wall seconds",
        "solve(",
    ):
        assert text in prompt
    assert "2.63598" not in prompt and "judge.py" not in prompt
    assert ("Random(42)" in prompt) == (task == "deepen")
    files, cfg = gh_e._reference()
    monkeypatch.setattr(quality, "design_task", lambda *_: task)
    record = {
        "config": cfg,
        "business": business.project(files, cfg),
        "strategy": {"seed": 42, "searchMode": "adaptive"},
        "contractVersion": 5,
        "baseline": _result(),
        "events": [],
        "qualityContext": quality.AUTONOMOUS_POLICY,
    }
    packed = worker.pack(scope.preview(files, cfg))
    start = {"id": "P01", "parent": "P00", "island": 1}
    prompt, _, grant = discovery.sample(record, start, packed, [])
    assert prompt == discovery.authorized(
        dict(grant, id="P01"), packed, [{"role": "user", "content": packed}]
    )
    for text in (
        "vehicle_cap",
        "publish(routes)",
        "服务开始时间窗",
        "5-second",
        "1000 位客户",
    ):
        assert text in prompt
    if task == "independent":
        assert "ALNS" not in prompt and "def remove(" not in prompt
    assert "独立测试集" not in prompt and "judge.py" not in prompt


def test_guards_are_separate_and_edits_win():
    files = scope.directory(Path("examples/projects/inventory"))
    cfg = scope.inspect(files)["config"]
    assert "不得增加" not in business.project(files, cfg)["goal"]
    assert cfg["guards"] == {"lost": "min"} and not cfg.get("searchGuards")
    cfg.update(
        description="新的问题",
        goal="新的目标",
        constraints="边界条件",
        interface="矩阵",
        soft="偏好",
    )
    view = business.project(files, cfg)
    assert all(view[k] == cfg[k] for k in view)
    assert view["goal"] == "新的目标"
    assert business.project(files, cfg | {"interface": "向量"})["interface"] == "向量"
    assert "business" not in business.prompt_config(cfg, {})
    assert "lost" not in json.dumps(view)


def test_cleared_constraints_stay_empty_for_both_import_paths():
    files = scope.directory(Path("examples/projects/vrptw"))
    cfg = scope.inspect(files)["config"]
    assert business.project(files, cfg)["constraints"]
    assert business.project(files, cfg | {"constraints": ""})["constraints"] == ""
    edited = cfg | {"description": "排程\n硬约束：旧规则", "constraints": ""}
    assert business.project({}, edited)["description"] == "排程"
    assert business.project({}, edited)["constraints"] == ""
