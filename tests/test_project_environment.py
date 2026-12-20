import json
import os
import shutil
import sys

import pytest

from algo_rsi.projects import environment, task

FILES = {
    "pyproject.toml": '[project]\ndependencies = ["idna==3.22"]\n',
    "solver.py": '''\
def solve(data):
    from importlib.util import find_spec
    import idna
    assert find_spec("openevolve") is None
    assert find_spec("packaging") is None
    return idna.encode(data).decode()
''',
    "judge.py": '''\
def evaluate(run, data):
    import idna
    value = run(data)
    valid = value == idna.encode(data).decode()
    return {"valid": valid, "score": len(value) if valid else None,
            "direction": "min", "metrics": {}, "feedback": ""}
''',
    "dev.json": '"例子.中国"',
}
CONFIG = {
    "entry": "solver.py:solve",
    "evaluator": "judge.py:evaluate",
    "development": "dev.json",
    "direction": "min",
    "guards": {},
}


@pytest.mark.parametrize(
    ("manifest", "message"),
    [
        ("[project", "格式错误"),
        ('[project]\ndynamic = ["dependencies"]', "静态声明"),
        ('[project]\ndependencies = "idna==3.22"', "须为数组"),
        ('[project]\ndependencies = ["idna>=3"]', "须使用"),
        ('[project]\ndependencies = ["idna @ https://example.com/idna.whl"]', "须使用"),
        ('[project]\ndependencies = ["idna==3.22; sys_platform==\'darwin\'"]', "须使用"),
        ('[project]\ndependencies = ["idna==3.22", "IDNA==3.22"]', "重复声明"),
        ('[project]\ndependencies = ["unknown==99.0"]', "未登记可信离线 wheel"),
    ],
)
def test_manifest_rejects_unsupported_dependencies(manifest, message):
    files = {"pyproject.toml": manifest}
    assert message in environment.describe(files)["error"]
    with pytest.raises(ValueError, match=message):
        environment.prepare(files)


def test_no_dependencies_need_no_uv(monkeypatch):
    monkeypatch.setattr(shutil, "which", lambda _: None)
    assert environment.describe({}) == {"dependencies": [], "error": ""}
    assert environment.prepare({})["dependencies"] == []
    with pytest.raises(ValueError, match="需要本机 uv"):
        environment.prepare(FILES)


@pytest.mark.skipif(
    sys.platform != "darwin" or not os.access("/usr/bin/sandbox-exec", os.X_OK),
    reason="project runner requires macOS sandbox-exec",
)
def test_cached_dependency_runs_in_judge_and_solver_and_refreezes():
    try:
        signature = json.loads(json.dumps(environment.prepare(FILES)))
    except ValueError as error:
        if "可信 wheel 缓存" in str(error):
            pytest.skip("offline uv cache must already contain idna==3.22")
        raise
    assert environment.prepare(FILES) == signature
    with pytest.raises(ValueError, match="运行失败"):
        task.score(FILES, CONFIG)
    assert task.score(FILES, CONFIG | {"environment": signature})["score"] == 22
    candidate = FILES | {"solver.py": "def solve(data): return 'wrong'\n"}
    assert not task.score(FILES, CONFIG | {"environment": signature}, candidate)["valid"]

    with pytest.raises(ValueError, match="签名不一致"):
        task.score(FILES, CONFIG | {"environment": signature | {"python": "invalid"}})
    changed = FILES | {"pyproject.toml": ""}
    with pytest.raises(ValueError, match="签名不一致"):
        task.score(changed, CONFIG | {"environment": signature})
