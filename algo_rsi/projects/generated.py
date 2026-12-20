"""Compose the two user rules as source. Only the project sandbox executes them."""

import ast
import csv
import json
from pathlib import Path

from . import child
from .scope import DEFINITION_TEXT, check, path

FILENAME = "assistant_judge.py"
ENTRY = FILENAME + ":evaluate"
MAX_BYTES = 16 * 1024

_HEADER = "# Algo RSI user rules v1\nfrom __future__ import annotations\n\n"
_SEPARATOR = "\n\n# --- Algo RSI scoring rule ---\n"
_FIXED = "\n\n# --- Algo RSI fixed runner ---\n"

# Authoring restrictions, not an isolation boundary. Keep the project runner's
# separate judge and solver processes, read-only snapshots and resource limits.
_MODULES = {
    "array",
    "bisect",
    "collections",
    "copy",
    "datetime",
    "decimal",
    "fractions",
    "functools",
    "heapq",
    "itertools",
    "json",
    "math",
    "numbers",
    "operator",
    "re",
    "statistics",
    "string",
    "typing",
}
_BLOCKED = {
    "breakpoint",
    "compile",
    "delattr",
    "dir",
    "eval",
    "exec",
    "getattr",
    "globals",
    "help",
    "input",
    "locals",
    "memoryview",
    "open",
    "setattr",
    "vars",
}


def _rule(source: str, name: str) -> None:
    check(
        isinstance(source, str) and 0 < len(source.encode()) <= MAX_BYTES,
        f"{name} 代码不能为空，最多 16 KiB",
    )
    check(_SEPARATOR not in source and _FIXED not in source, "请删除评测器分隔标记")
    try:
        body = ast.parse(source).body
    except (SyntaxError, ValueError, RecursionError, OverflowError) as exc:
        line = getattr(exc, "lineno", None)
        where = f" 第 {line} 行" if line else ""
        raise ValueError(f"{name}{where} 语法错误") from None
    error = f"请只提供 def {name}(case, result)，不含装饰器或默认参数"
    check(len(body) == 1 and isinstance(body[0], ast.FunctionDef), error)
    fn = body[0]
    args = fn.args
    check(
        fn.name == name
        and not fn.decorator_list
        and not fn.type_params
        and [a.arg for a in args.args] == ["case", "result"]
        and not (
            args.posonlyargs
            or args.kwonlyargs
            or args.defaults
            or args.vararg
            or args.kwarg
        ),
        error,
    )
    for hint in [fn.returns, *(arg.annotation for arg in args.args)]:
        if hint:
            check(not any(isinstance(n, ast.Call) for n in ast.walk(hint)), error)
    for node in ast.walk(fn):
        allowed = True
        if isinstance(node, ast.Import):
            allowed = all(item.name in _MODULES for item in node.names)
        elif isinstance(node, ast.ImportFrom):
            allowed = (
                not node.level
                and node.module in _MODULES
                and all(
                    item.name != "*" and not item.name.startswith("_")
                    for item in node.names
                )
            )
        elif isinstance(node, ast.Name):
            allowed = not node.id.startswith("__") and node.id not in _BLOCKED
        elif isinstance(node, ast.Attribute):
            allowed = not node.attr.startswith("_")
        elif isinstance(node, (ast.Global, ast.Nonlocal)):
            allowed = False
        if not allowed:
            raise ValueError(f"{name} 第 {node.lineno} 行含不支持的导入或操作")


def compose(checker: str, evaluator: str, direction: str) -> str:
    check(direction in ("min", "max"), "请选择评分方向")
    _rule(checker, "feasible")
    _rule(evaluator, "score")
    return (
        _HEADER
        + checker
        + _SEPARATOR
        + evaluator
        + _FIXED
        + _WRAPPER.replace("@direction@", direction)
    )


def split(source: str) -> tuple[str, str, str]:
    error = "固定评测代码发生变化，请重新生成评测器"
    check(isinstance(source, str) and source.startswith(_HEADER), error)
    checker, _, remainder = source[len(_HEADER) :].partition(_SEPARATOR)
    evaluator, _, wrapper = remainder.partition(_FIXED)
    for direction in ("min", "max"):
        if wrapper == _WRAPPER.replace("@direction@", direction):
            check(source == compose(checker, evaluator, direction), error)
            return checker, evaluator, direction
    raise ValueError(error)


def identified(files):
    return files.get(FILENAME, "").startswith(_HEADER)


def cases(files, name, label):
    error = f"{label}需要一个 JSON 对象、1–64 项数组或 1–64 行 CSV 数据"
    kind = Path(name).suffix.lower()
    check(name in files and name != "rsi.json" and kind in (".json", ".csv"), error)
    try:
        data = child._data(kind, files[name])
    except (ValueError, csv.Error, RecursionError, OverflowError):
        raise ValueError(error) from None
    rows = [data] if isinstance(data, dict) else data
    check(isinstance(rows, list) and 1 <= len(rows) <= 64, error)
    return rows


def validate(files: dict[str, str], config: dict) -> None:
    if not identified(files):
        return
    _, _, direction = split(files[FILENAME])
    check(
        isinstance(config, dict)
        and config.get("evaluator") == ENTRY
        and config.get("direction") == direction
        and isinstance(config.get("entry"), str)
        and config["entry"].partition(":")[0] != FILENAME
        and isinstance(config.get("targets"), list)
        and all(isinstance(k, str) and path(k) != FILENAME for k in config["targets"]),
        "请保持评测入口和评分方向不变，评测文件不能参与进化",
    )
    if "rsi.json" in files:
        from algo_rsi.definition import definition_text

        bound = json.loads(files["rsi.json"])
        check(
            isinstance(bound, dict)
            and all(
                config.get(key) == bound.get(key)
                for key in (
                    "goal",
                    "entry",
                    "development",
                    "test",
                    "targets",
                )
            )
            and definition_text(config)["constraints"]
            == definition_text(bound)["constraints"]
            and all(
                config.get(key, "") == bound.get(key, "")
                for key in DEFINITION_TEXT - {"constraints", "soft"}
            ),
            "实验定义已变化，请在助手中重新确认",
        )
    for key, label in (("development", "开发集"), ("test", "独立集")):
        if config.get(key):
            cases(files, config[key], label)


_WRAPPER = """def evaluate(run, data):
    from copy import deepcopy
    from math import isfinite

    def number(value):
        return ((type(value) is int and abs(value) <= 2**53 - 1)
                or (type(value) is float and isfinite(value)))

    def outcome(valid, message, checked, total=None):
        proof = {"checked": checked, "passed": valid, "checks": [message]}
        return {
            "valid": valid,
            "direction": "@direction@",
            "score": total,
            "metrics": {"cases": len(cases)},
            "feedback": message,
            "artifacts": {"feasibility": proof, "scores": scores if valid else []},
        }

    cases = [data] if isinstance(data, dict) else data if isinstance(data, list) else []
    scores = []
    if not cases or len(cases) > 64:
        return outcome(False, "请提供 1–64 个实例", False)
    total = 0
    for index, case in enumerate(cases, 1):
        prefix = f"第 {index} 例"
        result = run(case)
        try:
            passed = feasible(deepcopy(case), deepcopy(result))
        except Exception:
            return outcome(False, prefix + "的用户规则检查执行失败", False)
        if type(passed) is not bool:
            return outcome(False, prefix + "的 feasible 必须返回布尔值", False)
        if not passed:
            return outcome(False, prefix + "未通过用户规则检查", True)
        try:
            value = score(deepcopy(case), deepcopy(result))
        except Exception:
            return outcome(False, prefix + "的评分函数执行失败", False)
        if not number(value) or not number(total + value):
            return outcome(False, prefix + "的分数或总分无效", False)
        total += value
        scores.append(value)
    return outcome(True, f"{len(cases)} 例均通过用户规则检查", True, total)
"""
