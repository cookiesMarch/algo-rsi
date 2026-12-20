import json
from hashlib import sha256

import pytest

from algo_rsi.agent import provider
from algo_rsi.projects import scope
from algo_rsi.server import Problem, Workspace

CHECK = "def feasible(case, result):\n    return type(result) is int and result >= 0\n"
SCORE = 'def score(case, result):\n    return abs(case["a"] - result)\n'


@pytest.fixture
def conversation(tmp_path, monkeypatch):
    app = Workspace(tmp_path / "repo", tmp_path / "data", None)
    files = {
        "algorithm.py": "def solve(case):\n    return 2\n",
        "dev.json": '[{"a": 730004, "flag": "not_for_prompt"}]',
        "test.json": '[{"never_for_prompt":4}]',
        "secret_module.py": "# unselected_file",
    }
    cfg = scope.inspect(files)["config"] | {"targets": ["algorithm.py#function:solve"]}
    messages = []

    class Fake:
        def request(self, prompt, decode):
            messages.append(prompt)
            assert not any(
                t in prompt
                for t in (
                    "730004",
                    "not_for_prompt",
                    "never_for_prompt",
                    "unselected_file",
                )
            )
            context = json.loads(prompt.splitlines()[-1])
            d = context["definition"] | {
                "description": "Output an integer",
                "goal": "Minimize absolute error",
            }
            reply = {
                "answer": "请确认",
                "questions": ["是否有值域？"] if len(messages) == 1 else [],
                "definition": d,
                "checker": "",
                "evaluator": "",
            }
            if context["mode"] == "generate":
                reply.update(checker=CHECK, evaluator=SCORE)
            return {
                "status": "ok",
                "response": decode(json.dumps(reply)),
                "requested_model": "gpt-6.2-sol",
                "model": None,
                "prompt_sha256": sha256(prompt.encode()).hexdigest(),
                "usage": {"output_tokens": 42},
                "elapsed_ms": 1,
            }

    monkeypatch.setattr(provider, "codex", lambda model: Fake())

    def post(path, **body):
        return app.write("/api/assistant/" + path, body)

    meta = post("prepare", files=files, config=cfg)
    yield app, post, meta, messages
    app.close()


def test_conversation_draft_and_review(conversation):
    _app, post, meta, messages = conversation
    request = {
        "session": meta["session"],
        "definition": meta["definition"],
        "turn": 1,
        "mode": "chat",
        "confirmed": False,
        "consent": True,
        "message": "Help",
    }
    with pytest.raises(Problem):
        post("turn", **(request | {"consent": False}))
    assert not messages
    r = post("turn", **request)
    assert r["questions"]
    request.update(
        turn=2,
        definition=r["definition"] | {"constraints": "integer >= 0"},
        message="integer >= 0",
    )
    with pytest.raises(Problem):
        post("turn", **(request | {"confirmed": True, "mode": "generate"}))
    r = post("turn", **request)
    assert not r["questions"] and "是否有值域" in messages[-1]
    request.update(
        turn=3, mode="generate", confirmed=True, definition=r["definition"], message=""
    )
    last = post("turn", **request)
    assert len(messages) == 3
    with pytest.raises(Problem):
        post("turn", **request)
    fields = {
        "session": meta["session"],
        "definition": last["definition"],
        "checker": last["checker"],
        "evaluator": SCORE,
    }
    with pytest.raises(Problem):
        post(
            "apply",
            **(fields | {"definition": last["definition"] | {"goal": "changed"}}),
        )
    ticket = post("apply", **fields)
    draft = post("draft", **ticket)
    with pytest.raises(Problem):
        post("draft", **ticket)
    c = draft["config"]
    assert draft["assistant"]["checker"] == CHECK
    assert (
        c["evaluator"] == "assistant_judge.py:evaluate"
        and c["description"] == "Output an integer"
        and c["constraints"] == "integer >= 0"
    )
    assert draft["files"]["test.json"] == '[{"never_for_prompt":4}]'
    scope.validate(draft["files"], c)
    scope.validate(draft["files"], c | {"description": "新描述", "soft": "新偏好"})
    for change in (
        {"targets": ["secret_module.py#module"]},
        {"goal": "changed"},
        {"constraints": "changed"},
        {"interface": "changed"},
        {"restrictions": "changed"},
        {"test": ""},
    ):
        with pytest.raises(ValueError, match="确认"):
            scope.validate(draft["files"], c | change)
    oversized = draft["files"] | {"test.json": json.dumps(list(range(65)))}
    with pytest.raises(ValueError, match="独立"):
        scope.validate(oversized, c)
    assert len(messages) == 3


def test_no_widening_or_sensitive_prompt(conversation):
    _, post, meta, messages = conversation
    for extra in (
        {"targets": ["secret_module.py#module"]},
        {"description": "private /Users/operator/example"},
    ):
        with pytest.raises(Problem):
            post(
                "turn",
                session=meta["session"],
                definition=meta["definition"] | extra,
                consent=True,
                turn=1,
                confirmed=False,
                message="help",
                mode="chat",
            )
    assert not messages


def test_assistant_upload_preserves_csv_numeric_cells(tmp_path):
    app = Workspace(tmp_path / "repo", tmp_path / "data", None)
    files = {
        "algorithm.py": "def solve(case): return case['x'] * 2",
        "dev.csv": "x\n41\n",
        "test.csv": "z\n51\n",
    }
    cfg = scope.inspect(files)["config"] | {
        "development": "dev.csv",
        "test": "test.csv",
        "targets": ["algorithm.py#function:solve"],
    }
    reply = app.write(
        "/api/assistant/prepare", {"upload": True, "files": files, "config": cfg}
    )
    assert reply["context"]["data"] == {
        "format": "json",
        "count": 1,
        "schema": {"x": "int"},
    }
    assert json.loads(app.assistant.files["test.json"]) == [{"z": 51}]
    assert "51" not in json.dumps(reply["context"])
    app.close()


@pytest.mark.parametrize(
    "name,text",
    [
        ("dev.json", "42"),
        ("test.json", json.dumps(list(range(65)))),
        ("test.json", "null"),
        ("assistant_judge.py", "def solve(case): return 1"),
        ("test.json", '[{"a": 730004, "flag":"not_for_prompt"}]'),
    ],
)
def test_prepare_rejects_bad_data_or_collision_before_cost(conversation, name, text):
    app, post, _, messages = conversation
    with pytest.raises(Problem):
        post(
            "prepare",
            files=app.assistant.files | {name: text},
            config=app.assistant.config,
        )
    assert not messages


def test_generate_rejects_conflicting_echo():
    from algo_rsi.assistant import _decode
    from algo_rsi.rules import RuleError

    d = {
        "description": "integer",
        "goal": "absolute error",
        "constraints": ">=0",
        "direction": "min",
        "targets": ["a.py#module"],
    }
    raw = {
        "answer": "ok",
        "questions": [],
        "definition": d | {"direction": "max"},
        "checker": CHECK,
        "evaluator": SCORE,
    }
    with pytest.raises(RuleError):
        _decode(json.dumps(raw), d, True)


@pytest.mark.parametrize(
    ("constraints", "blocked"),
    [
        ("每例车次不得超过原版", True),
        ("Do not use an absolute cap; no more vehicles than baseline", True),
        ("客户需唯一覆盖，车次不比原版多", True),
        ("不限制相对原版车次，但成本不得超过基线", True),
        ("不限制相对原版车次", False),
        ("No baseline comparison is required", False),
        ("无需原版结果，车次不得超过 10", False),
    ],
)
def test_design_identifies_obvious_relative_constraints(constraints, blocked):
    from algo_rsi.assistant import _relative_policy

    assert (
        _relative_policy({"goal": "最小化成本", "constraints": constraints}, "")
        is blocked
    )


@pytest.mark.parametrize(
    "negative",
    [
        {"name": "拒绝", "outputs": [-1], "score": 1},
        {"name": "拒绝", "case": {"a": 1}, "outputs": [-1, -2], "score": None},
        {"name": "拒绝", "case": [1], "outputs": [-1], "score": None},
    ],
)
def test_design_reply_rejects_unusable_examples(negative):
    from algo_rsi.assistant import _decode
    from algo_rsi.rules import RuleError

    definition = {
        "description": "integer",
        "goal": "absolute error",
        "constraints": ">=0",
        "direction": "min",
        "targets": ["a.py#module"],
    }
    raw = {
        "answer": "可测试",
        "questions": [],
        "definition": definition,
        "checker": CHECK,
        "evaluator": SCORE,
        "examples": [{"name": "合法", "outputs": [1], "score": 0}, negative],
    }
    with pytest.raises(RuleError):
        _decode(json.dumps(raw), definition, True, design=True)


def test_design_confirmation_binds_discussion_and_approved_preview(
    tmp_path, monkeypatch
):
    files = {
        "solver.py": "def solve(case):\n    return case['choices'][0]\n",
        "README.md": "Choose a listed quantity and stay within the capacity.",
        "dev.json": '[{"choices":[4,6],"capacity":5}]',
        "test.json": '[{"held_out_value":[123]}]',
    }
    config = scope.inspect(files)["config"] | {
        "entry": "solver.py:solve",
        "evaluator": "",
        "development": "dev.json",
        "test": "test.json",
        "targets": ["solver.py#function:solve"],
    }
    calls = []
    examples = [
        {
            "name": "备选且未超容量",
            "case": {"choices": [4, 6], "capacity": 5},
            "outputs": [4],
            "score": 4,
        },
        {
            "name": "超出容量",
            "case": {"choices": [4, 6], "capacity": 5},
            "outputs": [6],
            "score": None,
        },
        {
            "name": "不在备选项",
            "case": {"choices": [4, 6], "capacity": 5},
            "outputs": [2],
            "score": None,
        },
    ]

    class Fake:
        def request(self, prompt, decode):
            calls.append(prompt)
            assert "held_out_value" not in prompt and "test.json" not in prompt
            assert files["README.md"] in prompt
            assert "independently computed expected score" in prompt
            assert "outputs only through that rejection" in prompt
            sent = json.loads(prompt.splitlines()[-1])
            definition = sent["definition"]
            is_generate = sent["mode"] == "generate"
            if not is_generate:
                definition = definition | {
                    "description": "选择处理量",
                    "goal": "总处理量最大",
                    "direction": "max",
                    "constraints": "只能选备选项且不能超容量",
                }
            raw = {
                "answer": "README 明确了备选项和容量约束。",
                "questions": ["处理量越大越好？建议最大化。"]
                if len(calls) == 1
                else [],
                "definition": definition,
                "checker": "def feasible(case, result):\n    return result in case['choices'] and result <= case['capacity']"
                if is_generate
                else "",
                "evaluator": "def score(case, result):\n    return result"
                if is_generate
                else "",
                "examples": examples if is_generate else [],
            }
            return {
                "status": "ok",
                "response": decode(json.dumps(raw)),
                "requested_model": "gpt-6.2-sol",
                "model": None,
                "prompt_sha256": sha256(prompt.encode()).hexdigest(),
                "elapsed_ms": 1,
            }

    monkeypatch.setattr(provider, "codex", lambda model: Fake())
    app = Workspace(tmp_path / "repo", tmp_path / "data", None)

    def post(path, body):
        return app.write("/api/assistant/" + path, body)

    try:
        prepared = post("prepare", {"unified": True, "files": files, "config": config})
        body = {
            "session": prepared["session"],
            "turn": 1,
            "designTests": True,
            "action": "generate",
            "read": ["README.md", "solver.py"],
            "sample": False,
            "soft": "",
            "consent": True,
            "confirmed": False,
            "mode": "chat",
            "definition": prepared["definition"],
            "message": "如何设置处理量实验？",
        }
        with pytest.raises(Problem, match="发送预览"):
            post("turn", body)
        post("preview", body | {"consent": False})
        with pytest.raises(Problem, match="发送预览"):
            post("turn", body | {"message": "changed"})
        first = post("turn", body)
        assert first["questions"] and first["proposal"] is None
        body.update(turn=2, definition=first["definition"], message="确认最大化。")
        with pytest.raises(Problem, match="回答待澄清"):
            post(
                "preview",
                body
                | {
                    "consent": False,
                    "confirmed": True,
                    "mode": "generate",
                    "definition": body["definition"] | {"description": "任意修改"},
                },
            )
        post("preview", body | {"consent": False})
        discussed = post("turn", body)
        assert discussed["proposal"] == discussed["definition"]
        body.update(
            turn=3,
            definition=discussed["proposal"],
            mode="generate",
            confirmed=True,
            message="",
        )
        with pytest.raises(Problem, match="采用并确认"):
            post("preview", body | {"consent": False})
        body["confirmationToken"] = discussed["confirmationToken"]
        with pytest.raises(Problem, match="采用并确认"):
            post("preview", body | {"consent": False, "soft": "更改软约束"})
        for confirmation in ({}, {"caseIndependent": False}):
            with pytest.raises(Problem, match="仅依赖当前实例"):
                post("preview", body | {"consent": False} | confirmation)
        body["caseIndependent"] = True
        post("preview", body | {"consent": False})
        result = post("turn", body)
        assert result["examples"] == examples

        change = {
            "session": prepared["session"],
            "definition": result["definition"],
            "action": "generate",
            "soft": "",
            "confirmed": True,
            "checker": result["checker"],
            "evaluator": result["evaluator"],
        }
        with pytest.raises(Problem, match="确认讨论"):
            post(
                "apply",
                change | {"definition": result["definition"] | {"goal": "其他目标"}},
            )
        applied = post("apply", change)
        assert applied["config"]["evaluator"] == "assistant_judge.py:evaluate"
        assert applied["files"]["test.json"] == files["test.json"]
        assert len(calls) == 3
    finally:
        app.close()
