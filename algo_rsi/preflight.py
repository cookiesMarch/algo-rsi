"""Report one real baseline pass. Timing is observational, outside score replay."""

import ast
import sys
from time import monotonic


def stamp(started):
    return {
        "durationMs": round((monotonic() - started) * 1000, 2),
        "python": ".".join(map(str, sys.version_info[:3])),
    }


def upload_error(body, error):
    # Recheck only on failure to locate a malformed upload. Never rerun a solver.
    from algo_rsi.custom import runtime

    for name, label in (("algorithm", "算法代码"), ("evaluator", "评测函数")):
        text = body.get(name)
        if not isinstance(text, str):
            continue
        text = text.replace("\r\n", "\n")
        try:
            runtime.validate_source(text, name)
        except ValueError as exc:
            line = ""
            if "语法错误" in str(exc):
                try:
                    compile(text, "<upload>", "exec", dont_inherit=True)
                except SyntaxError as syntax:
                    line = f"第 {syntax.lineno} 行 · " if syntax.lineno else ""
                except (RecursionError, ValueError, OverflowError):
                    pass
            return f"预检未通过 · {label} · {line}{exc}"
    return f"预检未通过 · {error}"


def _dependency_hint(files, file):
    # Hints only. Check actual execution first, so optional imports never gate a run.
    if file not in files:
        return None
    local = {p.removeprefix("src/").split("/")[0].removesuffix(".py") for p in files}
    try:
        module = ast.parse(files[file])
    except (SyntaxError, ValueError, RecursionError, OverflowError):
        return None
    for node in ast.walk(module):
        if isinstance(node, ast.Import):
            names = [item.name for item in node.names]
        elif isinstance(node, ast.ImportFrom) and not node.level and node.module:
            names = [node.module]
        else:
            continue
        for name in names:
            root = name.partition(".")[0]
            if root not in sys.stdlib_module_names and root not in local:
                return f"请检查依赖 · {file} 第 {node.lineno} 行 · {name}"
    return None


def project_error(files, config, error):
    message = str(error)
    if isinstance(config, dict):
        for role, key in (("求解器", "entry"), ("评测器", "evaluator")):
            entry = config.get(key)
            if message.startswith(role) and isinstance(entry, str):
                hint = None
                if "运行失败" in message:
                    hint = _dependency_hint(files, entry.partition(":")[0])
                return "预检未通过 · " + (hint or f"{entry} · {message}")
    return f"预检未通过 · {message}"
