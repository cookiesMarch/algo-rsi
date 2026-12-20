import json

import pytest

from algo_rsi.definition import Draft, definition_text
from algo_rsi.projects import scope


@pytest.fixture
def project():
    files = {
        "solver.py": "def solve(case):\n    return 1\n",
        "judge.py": "def evaluate(run, data):\n    return None\n",
        "dev.json": '[{"x": 1}]',
    }
    cfg = scope.inspect(files)["config"] | {
        "description": "描述",
        "goal": "目标",
        "targets": ["solver.py#function:solve"],
    }
    return files, cfg


def test_historical_description_is_read_without_mutation():
    for marker in ("硬约束", "约束"):
        old = {"description": f"描述\n{marker}：规则\n软约束：偏好"}
        assert definition_text(old) == {
            "description": "描述",
            "constraints": "规则",
            "soft": "偏好",
        }
        assert definition_text(old | {"constraints": ""})["constraints"] == ""
        assert old == {"description": f"描述\n{marker}：规则\n软约束：偏好"}


@pytest.mark.parametrize("field", sorted(scope.DEFINITION_TEXT))
def test_optional_fields_are_bounded_and_have_no_import_defaults(project, field):
    files, cfg = project
    assert field not in cfg
    for invalid in (None, 3, "x" * 1001):
        with pytest.raises(ValueError, match=field):
            scope.validate(files, cfg | {field: invalid})
        with pytest.raises(ValueError, match=field):
            scope.inspect(files | {"rsi.json": json.dumps({field: invalid})})
    assert (
        scope.inspect(files | {"rsi.json": json.dumps({field: "内容"})})["config"][
            field
        ]
        == "内容"
    )


def test_project_assistant_preserves_explicit_text_and_can_clear_it(project):
    files, cfg = project
    cfg |= {"constraints": "旧规则", "soft": "偏好", "interface": "solve(case)"}
    draft = Draft.prepare({"files": files, "config": cfg})
    applied = draft.local(
        {
            "definition": cfg | {"description": "手改描述", "constraints": ""},
            "soft": "手改偏好",
            "action": "reuse",
            "confirmed": True,
            "checker": "",
            "evaluator": "",
        }
    )
    new = applied["config"]
    assert new["description"] == "手改描述"
    assert new["constraints"] == ""
    assert new["soft"] == "手改偏好"
    assert new["interface"] == "solve(case)"
    assert new["targets"] == cfg["targets"]
    assert applied["files"]["judge.py"] == files["judge.py"]
    assert json.loads(applied["files"]["rsi.json"]) == new
