"""Static, local clues about rejection paths. No imports or calls into user code.

Only the upload interpreter can also provide per-case guard traces. A recognized
guard means its meaning is known, never that it ran or covered all business rules.
"""

import ast
from pathlib import PurePosixPath

_MAX_RULES = 16
_PRIVATE = {"env", "credentials", "secrets", "test", "tests", "passwords", "auth"}
_PREDICATES = {"check", "feasible", "is_feasible", "is_valid", "validate"}


def _source(name):
    path = PurePosixPath(name)
    return (
        path.suffix == ".py"
        and str(path) == name
        and all(
            part.isidentifier() and part.casefold() not in _PRIVATE
            for part in path.with_suffix("").parts
        )
    )


def _none(value):
    return value is None or isinstance(value, ast.Constant) and value.value is None


def _literal(node):
    return node.value if isinstance(node, ast.Constant) else None


def _text(node):
    code = ast.unparse(node)
    return code if len(code) <= 200 else code[:199] + "…"


def _bound(node):
    if isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.USub):
        return type(_literal(node.operand)) in (int, float)
    return type(_literal(node)) in (int, float) or (
        isinstance(node, ast.Subscript)
        and isinstance(node.value, ast.Name)
        and node.value.id == "case"
        and type(_literal(node.slice)) in (int, str)
    )


def _label(test: ast.expr) -> str | None:
    """Only label direct checks of the unmodified output, without guessing intent."""
    if (
        isinstance(test, ast.BoolOp)
        and isinstance(test.op, ast.Or)
        and len(test.values) == 2
        and {_text(t) for t in test.values}
        == {
            "not isinstance(result, int)",
            "isinstance(result, bool)",
        }
    ):
        return "结果须为整数（排除 bool）"
    negate = isinstance(test, ast.UnaryOp) and isinstance(test.op, ast.Not)
    expr = test.operand if negate else test
    if not isinstance(expr, ast.Compare):
        return None
    parts = [expr.left, *expr.comparators]
    if any(not isinstance(op, (ast.Lt, ast.LtE, ast.Gt, ast.GtE)) for op in expr.ops):
        return None
    if sum(_bound(p) for p in parts) != len(parts) - 1:
        return None
    for index, part in enumerate(parts):
        if not isinstance(part, ast.Name) or part.id != "result":
            continue
        if len(parts) == 2:
            lower = isinstance(expr.ops[0], (ast.Lt, ast.LtE)) ^ bool(index) ^ negate
            return "结果须满足" + ("下界" if lower else "上界")
        if len(parts) == 3 and index == 1 and negate:
            ascending = {isinstance(op, (ast.Lt, ast.LtE)) for op in expr.ops}
            if len(ascending) == 1:
                return "结果须满足上下界"
    return None


def _inline(fn: ast.FunctionDef) -> list[ast.If]:
    """The entire pre-score prefix must consist of unconditional reject guards."""
    if fn.decorator_list or [a.arg for a in fn.args.args] != ["case", "result"]:
        return []
    *guards, score = fn.body
    if ast.get_docstring(fn) is not None and guards:
        guards.pop(0)
    if (
        not isinstance(score, ast.Return)
        or not score.value
        or any(
            _none(n) or isinstance(n, (ast.IfExp, ast.NamedExpr))
            for n in ast.walk(score)
        )
    ):
        return []
    if not guards or len(guards) > _MAX_RULES:
        return []
    for guard in guards:
        if not (
            isinstance(guard, ast.If)
            and not guard.orelse
            and len(guard.body) == 1
            and isinstance(guard.body[0], ast.Return)
            and _none(guard.body[0].value)
            and _label(guard.test)
        ):
            return []
    return guards


def _fields(value):
    if isinstance(value, ast.Dict):
        return {_literal(k): v for k, v in zip(value.keys, value.values)}
    if (
        isinstance(value, ast.Call)
        and isinstance(value.func, ast.Name)
        and value.func.id == "dict"
    ):
        return {k.arg: k.value for k in value.keywords}
    return {}


def _rejection(node, predicate):
    last = node.body[-1]
    if isinstance(last, ast.Raise):
        return "此条件会触发异常"
    if not isinstance(last, ast.Return):
        return None
    value = last.value
    if _none(value) or predicate and _literal(value) is False:
        return _label(node.test) or "此条件可能拒绝结果"
    fields = _fields(value)
    if _literal(fields.get("valid")) is False:
        return _literal(fields.get("feedback")) or "此条件会判为无效"
    if (
        isinstance(value, ast.Call)
        and isinstance(value.func, ast.Name)
        and value.func.id in {"reject", "invalid", "failed"}
    ):
        return (value.args and _literal(value.args[0])) or "此条件可能拒绝结果"
    return None


def _walk(fn):
    pending = list(reversed(fn.body))
    while pending:
        node = pending.pop()
        if isinstance(node, (ast.FunctionDef, ast.ClassDef, ast.AsyncFunctionDef)):
            continue
        yield node
        pending.extend(reversed(list(ast.iter_child_nodes(node))))


def _bindings(tree, fn):
    imports = {}
    for node in [*tree.body, *fn.body]:
        if isinstance(node, ast.ImportFrom):
            for item in node.names:
                full = ".".join(filter(None, [node.module, item.name]))
                imports[item.asname or item.name] = (node.level, full)
        elif isinstance(node, ast.Import):
            for item in node.names:
                top = item.name.split(".")[0]
                imports[item.asname or top] = (0, item.name if item.asname else top)
    return imports


def _resolve(call, imports, path, files):
    """Resolve explicit imports against local Python paths only."""
    name = call.func
    parts = []
    while isinstance(name, ast.Attribute):
        parts.append(name.attr)
        name = name.value
    if not isinstance(name, ast.Name):
        return None
    if name.id not in imports:
        return None if parts else (path, name.id)
    level, module = imports[name.id]
    *prefix, fn = [*module.split("."), *reversed(parts)]
    if not prefix:
        return None
    parent = PurePosixPath(path).parent
    roots = [PurePosixPath("."), PurePosixPath("src"), parent]
    if level:
        if level > len(parent.parts):
            return None
        roots = [parent.parents[level - 2] if level >= 2 else parent]
    for root in roots:
        stem = root.joinpath(*prefix)
        for candidate in (str(stem.with_suffix(".py")), str(stem / "__init__.py")):
            if _source(candidate) and candidate in files:
                return candidate, fn
    return None


def _rule(path, node, label, expression):
    return {
        "source": path,
        "line": node.lineno,
        "label": str(label)[:120],
        "code": _text(expression),
    }


def analyze(files: dict[str, str], entry: str, *, upload: bool = False) -> dict:
    """Return conservative evidence for a local assistant or preflight view."""
    missing = {"state": "missing", "rules": [], "note": "未识别到可行性检查"}
    path, _, name = entry.partition(":")
    if not name or not _source(path) or path not in files:
        return missing
    rules, seen, trees = [], set(), {}
    pending = [(path, name, False, None)]
    uncertain = False
    try:
        while pending and len(seen) < 16 and len(rules) < _MAX_RULES:
            path, name, predicate, local = pending.pop()
            if (path, name, local) in seen:
                continue
            seen.add((path, name, local))
            if path not in trees:
                if len(files[path]) > 256 * 1024 or len(trees) == 8:
                    uncertain = True
                    break
                trees[path] = ast.parse(files[path].removeprefix("\ufeff"))
            tree = trees[path]
            definitions = {
                n.name: n for n in tree.body if isinstance(n, ast.FunctionDef)
            }
            fn = local or definitions.get(name)
            if fn is None:
                uncertain |= len(seen) == 1 or predicate
                continue
            if (
                upload
                and len(seen) == 1
                and len(tree.body) == 1
                and (guards := _inline(fn))
            ):
                return {
                    "state": "recognized",
                    "rules": [_rule(path, n, _label(n.test), n.test) for n in guards],
                    "note": "已识别评测器中的拒绝条件，预检时逐例核对执行情况",
                }
            imports = _bindings(tree, fn)
            nested = {n.name: n for n in fn.body if isinstance(n, ast.FunctionDef)}
            guarded = set()
            for node in _walk(fn):
                if len(rules) >= _MAX_RULES:
                    break
                if isinstance(node, ast.If) and (label := _rejection(node, predicate)):
                    rules.append(_rule(path, node, label, node.test))
                    guarded.update(ast.walk(node.test))
                elif isinstance(node, ast.Assert):
                    label = _literal(node.msg) or "断言条件"
                    rules.append(_rule(path, node, label, node.test))
                    guarded.update(ast.walk(node.test))
                elif isinstance(node, ast.Return):
                    valid = _fields(node.value).get("valid")
                    if valid and not isinstance(valid, ast.Constant):
                        guarded.update(ast.walk(valid))
                        rules.append(_rule(path, node, "评测器有效性判定", valid))
                    elif (
                        predicate
                        and node.value
                        and not isinstance(node.value, ast.Constant)
                    ):
                        rules.append(_rule(path, node, "检查函数返回值", node.value))
                    uncertain |= _none(node.value) or _literal(valid) is False
                elif isinstance(node, ast.IfExp):
                    uncertain |= _none(node.body) or _none(node.orelse)
                elif isinstance(node, ast.Call):
                    target = _resolve(node, imports, path, files)
                    if not target:
                        continue
                    helper = nested.get(target[1]) if target[0] == path else None
                    if (
                        (helper or target[0] != path or target[1] in definitions)
                        and (*target, helper) not in seen
                        and len(pending) < 32
                    ):
                        guard = predicate or node in guarded or target[1] in _PREDICATES
                        pending.append((*target, guard, helper))
        uncertain |= bool(pending)
    except (ValueError, SyntaxError, TypeError, RecursionError, OverflowError):
        uncertain = True
    if not rules and not uncertain:
        return missing
    return {
        "state": "review",
        "rules": rules,
        "note": "检查覆盖待确认，请核对代码和分支。静态识别不能证明实际执行。",
    }
