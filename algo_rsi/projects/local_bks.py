"""Local display metadata. Never add the reference to the search journal or files."""

import ast
import json
import math

from algo_rsi.experiment.records import save

from .scope import check


def validate(value):
    check(
        value is None or (type(value) in (int, float) and abs(value) <= 2**53 - 1),
        "已知最佳值 BKS 须为有限数值或留空",
    )
    return value


def declared(files, evaluator):
    """Read only an explicit module literal, without importing or running the judge."""
    code = files.get(evaluator.partition(":")[0], "")
    try:
        values = [
            node.value
            for node in ast.parse(code).body
            if isinstance(node, ast.Assign)
            and len(node.targets) == 1
            and isinstance(node.targets[0], ast.Name)
            and node.targets[0].id == "BKS"
        ]
        if len(values) != 1:
            return None
        node = values[0]
        if (
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Name)
            and node.func.id in ("Fraction", "Decimal")
            and len(node.args) == 1
            and not node.keywords
            and isinstance(node.args[0], ast.Constant)
            and isinstance(node.args[0].value, str)
        ):
            value = float(node.args[0].value)
        else:
            value = (
                ast.literal_eval(node)
                if isinstance(node, (ast.UnaryOp, ast.Constant))
                else None
            )
        if (
            type(value) in (int, float)
            and abs(value) <= 2**53 - 1
            and math.isfinite(value)
        ):
            return {"value": value, "source": "evaluator"}
    except (SyntaxError, RecursionError, TypeError, ValueError, OverflowError):
        pass
    return None


def initial(files, evaluator, preset):
    hint = declared(files, evaluator)
    if preset is None or "bks" not in preset:
        return hint
    value = validate(preset["bks"])
    check(
        not hint or value is None or hint["value"] == value,
        "rsi-budget.json 的 bks 与评测器声明不同，请核对参考值",
    )
    return {"value": value, "source": "project"} if value is not None else None


def choose(value, default):
    if validate(value) is None:
        return None
    if default and value == default["value"]:
        return default
    return {"value": value, "source": "manual"}


def store(data, key, reference):
    folder = data / "local-references"
    check(not folder.is_symlink())
    folder.mkdir(mode=0o700, exist_ok=True)
    save(folder / (key + ".json"), {"version": 1, "run": key, "localBks": reference})


def view(data, key):
    path = data / "local-references" / (key + ".json")
    if not path.exists():
        return {}
    try:
        if path.is_symlink() or path.parent.is_symlink() or path.stat().st_size > 512:
            return {"localBks": None}
        doc = json.loads(path.read_text())
        if isinstance(doc, dict) and doc.get("version") == 1 and doc.get("run") == key:
            item = doc.get("localBks")
            if isinstance(item, dict) and item.get("source") in (
                "project",
                "manual",
                "evaluator",
            ):
                value = validate(item.get("value"))
                if value is not None:
                    return {"localBks": {"value": value, "source": item["source"]}}
    except (ValueError, OSError, RecursionError):
        pass
    return {"localBks": None}
