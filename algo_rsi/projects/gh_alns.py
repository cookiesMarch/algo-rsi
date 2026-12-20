"""Validate and execute the registered GH1000 ALNS policy in the native sandbox."""

import ast
import io
import re
import sys
import sysconfig
from functools import cache
from hashlib import sha256
from pathlib import Path
from textwrap import dedent

from . import gh_native, scope

ROOT = Path(__file__).resolve().parents[2] / "examples" / "gh1000-c"
_SHA = {
    "solver.py": "4c109d1d3a69fe662bc847d5b024079cbab62c3f854c856d533cb9f09c52adb6",
    "judge.py": "fab6a1ef10710103e4567b457410287a8f2117c062bf4427a5d50692f525d594",
    "policy.py": "74bb1e3840c6bd073818cdbc4231085e22b1529b8c57f369a853cdfd22d7445b",
    "original_policy.py": "3f3c36572a17e174b81e0c37d6e7976e7cdac2e2ad623f940dd5ceca5bbc27fe",
}
_FUNCTIONS = {
    "parameters": ("customers", "mean_window"),
    "construct": ("extra", "delay", "slack"),
    "destroy": ("space", "window", "demand"),
    "repair": ("extra", "regret", "slack"),
    "local_search": ("move", "before", "after", "progress"),
    "acceptance": ("loss", "threshold", "progress", "stale"),
    "selection": ("weight", "reward", "progress"),
}
_BOOLEANS = {"local_search", "acceptance"}
_ARITHMETIC = (ast.Add, ast.Sub, ast.Mult, ast.Div, ast.FloorDiv, ast.Mod)
_COMPARE = (ast.Eq, ast.NotEq, ast.Lt, ast.LtE, ast.Gt, ast.GtE)


@cache
def _frozen_sources(total_distance=False):
    root = ROOT.with_name("gh1000-c-distance") if total_distance else ROOT
    expected = _SHA
    if total_distance:
        from .gh_distance import C

        expected = _SHA | {"judge.py": C.judge_sha}
    try:
        files = {name: (root / name).read_bytes().decode("utf-8") for name in expected}
    except (OSError, UnicodeError) as exc:
        raise gh_native.RunnerUnavailable("缺少已登记的 GH1000 ALNS 源码") from exc
    if any(
        sha256(source.encode()).hexdigest() != expected[name]
        for name, source in files.items()
    ):
        raise gh_native.RunnerUnavailable("GH1000 ALNS 源码与登记摘要不符")
    return files


def _regions(source):
    spans, _ = scope._spans("policy.py", source)
    spans = sorted(
        (start, end, key.split(":")[-1])
        for key, (start, end) in spans.items()
        if key.startswith("policy.py#block:")
    )
    if tuple(name for _, _, name in spans) != tuple(_FUNCTIONS):
        raise ValueError("GH1000 ALNS 策略块不匹配")
    lines = io.StringIO(source, newline="").readlines()
    blocks = {}
    previous = 0
    fixed = []
    for start, end, name in spans:
        fixed.append(lines[previous:start])
        blocks[name] = "".join(lines[start:end])
        previous = end
    return [*fixed, lines[previous:]], blocks


def _numeric(node, numeric, flags):
    if isinstance(node, ast.Constant):
        return type(node.value) in (int, float) and abs(node.value) <= 10**9
    if isinstance(node, ast.Name):
        return node.id in numeric
    if isinstance(node, ast.UnaryOp):
        return isinstance(node.op, (ast.UAdd, ast.USub)) and _numeric(
            node.operand, numeric, flags
        )
    if isinstance(node, ast.BinOp):
        return isinstance(node.op, _ARITHMETIC) and all(
            _numeric(expr, numeric, flags) for expr in (node.left, node.right)
        )
    if isinstance(node, ast.IfExp):
        return _predicate(node.test, numeric, flags) and all(
            _numeric(expr, numeric, flags) for expr in (node.body, node.orelse)
        )
    if isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
        return (
            not node.keywords
            and (
                (node.func.id == "abs" and len(node.args) == 1)
                or (node.func.id in {"min", "max"} and 2 <= len(node.args) <= 8)
            )
            and all(_numeric(expr, numeric, flags) for expr in node.args)
        )
    return False


def _predicate(node, numeric, flags):
    if isinstance(node, ast.Constant):
        return type(node.value) is bool
    if isinstance(node, ast.Name):
        return node.id in flags
    if isinstance(node, ast.Compare):
        return all(isinstance(op, _COMPARE) for op in node.ops) and all(
            _numeric(expr, numeric, flags) for expr in (node.left, *node.comparators)
        )
    if isinstance(node, ast.BoolOp):
        return all(_predicate(expr, numeric, flags) for expr in node.values)
    if isinstance(node, ast.UnaryOp):
        return isinstance(node.op, ast.Not) and _predicate(node.operand, numeric, flags)
    if isinstance(node, ast.IfExp):
        return all(
            _predicate(expr, numeric, flags)
            for expr in (node.test, node.body, node.orelse)
        )
    return False


def _parameters(node, numeric):
    if isinstance(node, ast.IfExp):
        return _predicate(node.test, numeric, ()) and all(
            _parameters(branch, numeric) for branch in (node.body, node.orelse)
        )
    if not (
        isinstance(node, ast.Tuple)
        and len(node.elts) == 4
        and all(
            isinstance(item, ast.Constant) and type(item.value) is int
            for item in node.elts
        )
    ):
        return False
    neighbours, low, high, passes = (item.value for item in node.elts)
    return 1 <= neighbours <= 150 and 1 <= low <= high <= 200 and 0 <= passes <= 5


def validate(source: str) -> None:
    """Admit only bounded expressions in the seven frozen function bodies."""
    if not isinstance(source, str) or len(source) > 20_000 or "\x00" in source:
        raise ValueError("GH1000 ALNS 策略源码无效")
    reference, _ = _regions(_frozen_sources()["policy.py"])
    try:
        fixed, blocks = _regions(source)
        if fixed != reference:
            raise ValueError("不可修改 GH1000 ALNS 策略块外代码")
        for name, body in blocks.items():
            tree = ast.parse(dedent(body))
            if sum(1 for _ in ast.walk(tree)) > 128:
                raise ValueError(f"GH1000 ALNS {name} 表达式超出复杂度限制")
            if len(tree.body) != 1 or not isinstance(tree.body[0], ast.Return):
                raise ValueError(f"GH1000 ALNS {name} 只允许一个 return 表达式")
            node = tree.body[0].value
            numeric = _FUNCTIONS[name]
            if name == "parameters":
                accepted = _parameters(node, numeric)
            elif name in _BOOLEANS:
                accepted = _predicate(node, numeric, ())
            else:
                flags = ("single", "use_regret") if name == "repair" else ()
                accepted = _numeric(node, numeric, flags)
            if not accepted:
                raise ValueError(f"GH1000 ALNS {name} 表达式不在受控范围内")
        compile(source, "policy.py", "exec")
    except (SyntaxError, RecursionError, OverflowError) as exc:
        raise ValueError("GH1000 ALNS 策略源码语法无效") from exc


def _command(root):
    python = Path(sys.executable).resolve()
    stdlib = Path(sysconfig.get_path("stdlib")).resolve()
    if sys.version_info[:2] != (3, 12) or not (python.is_file() and stdlib.is_dir()):
        raise gh_native.RunnerUnavailable("缺少 GH1000 ALNS Python 3.12 标准库环境")
    return gh_native._sandbox_command(
        root, python, stdlib, Path(gh_native.__file__).resolve()
    )


def check_environment(*, total_distance=False) -> None:
    """Check the registered sandbox and imports without opening either dataset."""
    try:
        if gh_native._run_sandbox(None, _frozen_sources(total_distance), _command) == {
            "ready": True
        }:
            return
    except ValueError as exc:
        raise gh_native.RunnerUnavailable("GH1000 ALNS 运行环境预检失败") from exc
    raise gh_native.RunnerUnavailable("GH1000 ALNS 运行环境预检失败")


def solve(row: dict, source: str | None, *, deadline: float | None = None) -> dict:
    return _solve(row, source, deadline=deadline)


def solve_distance(
    row: dict, source: str | None, *, deadline: float | None = None
) -> dict:
    return _solve(row, source, deadline=deadline, total_distance=True)


def _solve(row, source, *, deadline, total_distance=False):
    """Run one fixed-seed case. None selects the frozen ALNS original."""
    gh_native._check_deadline(deadline)
    if (
        not isinstance(row, dict)
        or not isinstance(row.get("raw"), str)
        or len(row["raw"]) > 120_000
        or not isinstance(row.get("name"), str)
        or not re.fullmatch(r"[A-Za-z0-9_]{1,64}", row["name"])
        or not isinstance(row.get("sha256"), str)
        or not re.fullmatch(r"[a-f0-9]{64}", row["sha256"])
    ):
        raise ValueError("GH1000 ALNS 实例格式无效")
    files = _frozen_sources(total_distance)
    if source is not None:
        validate(source)
        files = files | {"policy.py": source}
    request = {key: row[key] for key in ("name", "raw", "sha256")}
    request["original"] = source is None
    return gh_native._validate_result(
        gh_native._run_sandbox(request, files, _command, deadline=deadline)
    )
