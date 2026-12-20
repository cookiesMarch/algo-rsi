from pathlib import Path

import pytest

from algo_rsi.projects import gh_e, scope, search
from algo_rsi.server import Problem, Workspace


@pytest.mark.parametrize("folder", ["circle-packing", "vrptw"])
def test_registered_draft_edits_only_business_presentation(
    tmp_path, monkeypatch, folder
):
    project = scope.directory(Path("examples/quickstart") / folder)
    app = Workspace(tmp_path / "repo", tmp_path / "data", None)
    try:
        draft = app.write("/api/projects/inspect", {"files": project})
        assert draft["fixedRules"] and draft["draft"]["constraints"]
        cfg = (
            draft["config"]
            | draft["draft"]
            | {
                "title": "新名称",
                "description": "从用户角度重述问题",
                "soft": "优先保留方案结构",
            }
        )
        approval = draft["intake"]["environment"]["dependencies"]
        body = draft["quickstart"] | {
            "snapshot": draft["snapshot"],
            "config": cfg,
            "trusted": True,
            "approvedDependencies": approval,
        }
        for changes, message in (
            ({"goal": "用不同的评分"}, "优化目标"),
            ({"constraints": ""}, "硬约束"),
            ({"direction": "min" if cfg["direction"] == "max" else "max"}, "原始执行"),
        ):
            with pytest.raises(Problem, match=message):
                app.write("/api/projects/plan", body | {"config": cfg | changes})

        def checked(files, config, *args, **kwargs):
            assert config["title"] == cfg["title"]
            assert config["description"] == cfg["description"]
            assert config["soft"] == cfg["soft"]
            assert config["goal"] == draft["config"]["goal"]
            assert "rsi-budget.json" not in files
            if folder == "vrptw":
                gh_e.require_original(files, config)
            raise ValueError("已进入原始评测路径")

        monkeypatch.setattr(search, "prepare", checked)
        monkeypatch.setattr(
            "algo_rsi.projects.environment.prepare",
            lambda _files: {"solverSeconds": 200},
        )
        with pytest.raises(Problem, match="已进入原始评测路径"):
            app.write("/api/projects/plan", body)
    finally:
        app.close()
