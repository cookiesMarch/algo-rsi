"""Read the registered project and its one editable symbol, without importing its code."""

import ast
import subprocess
from hashlib import sha256
from pathlib import Path

TARGET = "vrptw/priority.py"
CALLER = "vrptw/solver.py"
# Only priority.py can evolve. A same-named call does not prove its runtime binding.
CALLER_SHA256 = "f21b637fb599de4d1cdbc462cd0fff59ddfdc9ade5d4079ec78c774010d21c56"
RUNTIME_INPUTS = (".python-version", "uv.lock", "pyproject.toml", "scripts/check.sh")
SIGNATURE = "def priority(cost: float, second: float, demand: int, due: int) -> float:"


def locate(files: dict[str, str]) -> dict:
    source = files.get(TARGET, "")
    if len(source) > 4096 or not source.startswith(SIGNATURE + "\n    return "):
        raise ValueError("回插函数缺失、签名改变或上下文超长")
    caller = files.get(CALLER, "")
    if sha256(caller.encode()).hexdigest() != CALLER_SHA256:
        raise ValueError("调用方与登记求解器不一致，无法确认函数绑定")
    try:
        tree = ast.parse(source)
        solver = ast.parse(caller)
    except SyntaxError as error:
        raise ValueError("无法解析回插函数或调用方") from error
    fn = tree.body[0]
    if (
        len(tree.body) != 1
        or len(fn.body) != 1
        or not isinstance(fn.body[0], ast.Return)
    ):
        raise ValueError("期望唯一函数和一个返回表达式")
    if ast.get_source_segment(source, fn) + "\n" != source:
        raise ValueError("函数外有额外文本")
    calls = [
        node
        for node in ast.walk(solver)
        if isinstance(node, ast.Call)
        and isinstance(node.func, ast.Name)
        and node.func.id == fn.name
    ]
    if len(calls) != 1 or len(calls[0].args) != len(fn.args.args) or calls[0].keywords:
        raise ValueError("无法确定唯一的直接调用")
    call = calls[0]
    parents = [
        node
        for node in ast.walk(solver)
        if isinstance(node, ast.FunctionDef) and call in ast.walk(node)
    ]
    if len(parents) != 1:
        raise ValueError("调用函数不明确")
    return {
        "path": TARGET,
        "symbol": fn.name,
        "signature": SIGNATURE,
        "source": source,
        "sha256": sha256(source.encode()).hexdigest(),
        "inputs": {arg.arg: ast.unparse(arg.annotation) for arg in fn.args.args},
        "caller": {"path": CALLER, "symbol": parents[0].name, "line": call.lineno},
    }


def project(root: Path) -> dict:
    """Inspect a controller-selected checkout. The UI cannot supply a path."""

    def git(*args: str) -> str:
        return subprocess.check_output(["git", *args], cwd=root, text=True).strip()

    if git("rev-parse", "--show-prefix"):
        raise ValueError("请提供项目根目录")
    sha = git("rev-parse", "HEAD")
    if git("status", "--porcelain", "--", "vrptw", "tests", *RUNTIME_INPUTS):
        raise ValueError("项目源码、测试或运行配置存在未提交变更")
    names = git(
        "ls-tree", "-r", "--name-only", sha, "--", "vrptw", "tests"
    ).splitlines()
    tests = [
        name for name in names if name.startswith("tests/") and name.endswith(".py")
    ]
    files = {}
    for name in names:
        if not name.startswith("vrptw/") or not name.endswith(".py"):
            continue
        blob = subprocess.check_output(
            ["git", "cat-file", "blob", f"{sha}:{name}"], cwd=root
        )
        path = Path(root) / name
        if path.is_symlink() or path.read_bytes() != blob:
            raise ValueError(f"登记源码与提交不一致：{name}")
        files[name] = blob.decode()
    if "tests/test_baseline.py" not in tests:
        raise ValueError("缺少已登记的回归测试")
    return {
        "sha": sha,
        "files": files,
        "target": locate(files),
        "tests": tests,
        "testCommand": "uv run --frozen pytest",
    }
