"""Inspect a registered local checkout without importing candidate code."""

import ast
import subprocess
from hashlib import sha256
from pathlib import Path

TARGET = "scheduling/priority.py"
SIGNATURE = "def priority(duration: int, weight: int, due: int) -> float:"
CALLER = "scheduling/solver.py"
CALLER_SHA256 = "207bcd3d7178a66ef2d50b43b7ed02eb14d43ce01a438797fbbbbe57c435eba1"
RUNTIME_INPUTS = (".python-version", "uv.lock", "pyproject.toml", "scripts/check.sh")


def locate(files: dict[str, str]) -> dict:
    # The controller additionally compares the entire file to its rule renderer.
    source = files.get(TARGET, "")
    if len(source) > 4096 or not source.startswith(SIGNATURE + "\n    return "):
        raise ValueError("优先级函数缺失、签名改变或上下文超长")
    caller = files.get(CALLER, "")
    if sha256(caller.encode()).hexdigest() != CALLER_SHA256:
        raise ValueError("调用方与登记求解器不一致")
    try:
        tree = ast.parse(source)
    except SyntaxError as error:
        raise ValueError("优先级函数语法错误") from error
    fn = tree.body[0]
    if (
        len(tree.body) != 1
        or len(fn.body) != 1
        or not isinstance(fn.body[0], ast.Return)
        or fn.body[0].value is None
        or ast.get_source_segment(source, fn) + "\n" != source
        or fn.end_lineno != 2
    ):
        raise ValueError("期望唯一函数和一个返回表达式")
    # The registered solver has a single direct call inside solve.
    (call,) = (
        node
        for node in ast.walk(ast.parse(caller))
        if isinstance(node, ast.Call)
        and isinstance(node.func, ast.Name)
        and node.func.id == fn.name
    )
    return {
        "path": TARGET,
        "symbol": fn.name,
        "signature": SIGNATURE,
        "source": source,
        "sha256": sha256(source.encode()).hexdigest(),
        "inputs": {arg.arg: ast.unparse(arg.annotation) for arg in fn.args.args},
        "caller": {"path": CALLER, "symbol": "solve", "line": call.lineno},
    }


def project(root: Path) -> dict:
    def git(*args: str) -> str:
        return subprocess.check_output(["git", *args], cwd=root).decode().strip()

    if git("rev-parse", "--show-prefix"):
        raise ValueError("请提供项目根目录")
    sha = git("rev-parse", "HEAD")
    if git("status", "--porcelain", "--", "scheduling", "tests", *RUNTIME_INPUTS):
        raise ValueError("项目源码、测试或运行配置存在未提交变更")
    names = git(
        "ls-tree", "-r", "--name-only", sha, "--", "scheduling", "tests"
    ).splitlines()
    tests = [n for n in names if n.startswith("tests/") and n.endswith(".py")]
    if "tests/test_scheduling.py" not in tests:
        raise ValueError("缺少已登记的排程回归测试")
    files = {}
    for name in names:
        if not name.startswith("scheduling/") or not name.endswith(".py"):
            continue
        path = Path(root) / name
        blob = subprocess.check_output(
            ["git", "cat-file", "blob", f"{sha}:{name}"], cwd=root
        )
        if path.is_symlink() or path.read_bytes() != blob:
            raise ValueError(f"登记源码与提交不一致：{name}")
        files[name] = blob.decode()
    return {
        "sha": sha,
        "files": files,
        "target": locate(files),
        "tests": tests,
        "testCommand": "uv run --frozen pytest",
    }
