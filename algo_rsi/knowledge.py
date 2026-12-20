"""Read local experiment evidence as text and ASTs, never as executable modules."""

import ast
import json
import math
import sys
from collections import deque
from itertools import islice
from pathlib import PurePosixPath

from algo_rsi.agent.provider import check_model_text
from algo_rsi.custom.runtime import CHECK_MARKER
from algo_rsi.projects import generated, supplement

_FILE = 24 * 1024
_TOTAL = 96 * 1024
_DIRECTIONS = {"min": "最小化", "max": "最大化"}
_PRIVATE = {"env", "secrets", "credentials", "passwords", "auth", "test", "tests"}


def _clip(text, limit):
    suffix = "…（已截断）"
    if len(text) <= limit:
        return text
    return text[: limit - len(suffix)] + suffix if limit >= len(suffix) else ""


def _safe(value):
    if not isinstance(value, str):
        return ""
    try:
        check_model_text([value])
    except ValueError:
        return ""
    return value


def _source_path(name):
    path = PurePosixPath(name)
    return (
        path.suffix == ".py"
        and name == str(path)
        and not path.is_absolute()
        and all(p.isidentifier() for p in path.with_suffix("").parts)
        and not _PRIVATE.intersection(p.casefold() for p in path.with_suffix("").parts)
    )


def _used_imports(tree, entry):
    """Exclude modules referenced only by other entry points or unused helpers."""
    definitions = {
        n.name: n for n in tree.body if isinstance(n, (ast.FunctionDef, ast.ClassDef))
    }
    for node in tree.body:
        if isinstance(node, ast.Assign):
            definitions.update(
                {t.id: node for t in node.targets if isinstance(t, ast.Name)}
            )
    todo = [definitions[entry]] if entry in definitions else []
    attributes = {}
    imports = [n for n in tree.body if isinstance(n, (ast.Import, ast.ImportFrom))]
    used = {entry}
    while todo:
        for n in ast.walk(todo.pop()):
            if isinstance(n, (ast.Import, ast.ImportFrom)):
                imports.append(n)
            if isinstance(n, ast.Attribute) and isinstance(n.value, ast.Name):
                attributes.setdefault(n.value.id, set()).add(n.attr)
            if (
                isinstance(n, ast.Name)
                and isinstance(n.ctx, ast.Load)
                and n.id not in used
            ):
                used.add(n.id)
                if n.id in definitions:
                    todo.append(definitions[n.id])
    return used, attributes, imports


def _dependencies(filename, files, references):
    """Resolve static imports with the same roots as the isolated child."""
    parent = PurePosixPath(filename).parent
    used, attributes, imports = references
    for node in imports:
        level = getattr(node, "level", 0)
        if level > len(parent.parts):
            continue
        roots = [PurePosixPath("."), PurePosixPath("src"), parent]
        if level:
            roots = [PurePosixPath(*parent.parts[: len(parent.parts) - level + 1])]
        module = getattr(node, "module", None)
        for item in node.names:
            alias = item.asname or item.name.partition(".")[0]
            if alias not in used and alias != "*":
                continue
            names = [module] if module else []
            if item.name != "*":
                names.append(f"{module}.{item.name}" if module else item.name)
            for name in names:
                if not level and name.partition(".")[0] in sys.stdlib_module_names:
                    continue
                for root in roots:
                    stem = root.joinpath(*name.split("."))
                    options = (str(stem.with_suffix(".py")), str(stem / "__init__.py"))
                    found = next((opt for opt in options if opt in files), None)
                    if found:
                        if module and name == module:
                            yield found, item.name, alias
                        elif attributes.get(alias):
                            for symbol in sorted(attributes[alias])[:8]:
                                yield found, symbol, alias + "." + symbol
                        else:
                            yield found, "", ""
                        break


def _expression(node):
    return _clip(ast.unparse(node), 240)


def _fields(value):
    if isinstance(value, ast.Dict):
        return {
            k.value: v
            for k, v in zip(value.keys, value.values)
            if isinstance(k, ast.Constant)
        }
    if (
        isinstance(value, ast.Call)
        and isinstance(value.func, ast.Name)
        and value.func.id == "dict"
    ):
        return {k.arg: k.value for k in value.keywords}
    return {"score": value}


def _statements(fn):
    stack = list(fn.body)
    while stack:
        stmt = stack.pop()
        if isinstance(stmt, (ast.FunctionDef, ast.ClassDef, ast.AsyncFunctionDef)):
            continue
        yield stmt
        stack.extend(n for n in ast.iter_child_nodes(stmt) if isinstance(n, ast.stmt))


def _literal(node):
    return node.value if isinstance(node, ast.Constant) else None


def _evaluation(fn, tree):
    """Extract explicit rejection conditions and scores, following local return calls."""
    helpers = {n.name: n for n in tree.body if isinstance(n, ast.FunctionDef)}
    pending, visited = [fn], set()
    rules, expressions, directions = [], [], set()
    while pending and len(visited) < 8:
        current = pending.pop()
        if current in visited:
            continue
        visited.add(current)
        nodes = sorted(_statements(current), key=lambda n: n.lineno)
        names = {}
        for node in nodes:
            if (
                isinstance(node, ast.Assign)
                and len(node.targets) == 1
                and isinstance(node.targets[0], ast.Name)
            ):
                names[node.targets[0].id] = node.value
            if isinstance(node, ast.If) and isinstance(node.body[-1], ast.Return):
                result = node.body[-1].value
                if not result or (
                    isinstance(result, ast.Constant) and result.value is None
                ):
                    rules.append(_expression(node.test))
            if not isinstance(node, ast.Return) or node.value is None:
                continue
            value = node.value
            if isinstance(value, ast.Name):
                value = names.get(value.id, value)
            if isinstance(value, ast.Call) and isinstance(value.func, ast.Name):
                call = value.func.id
                if call == "invalid" and value.args:
                    reason = _literal(value.args[0])
                    rules.append(
                        reason
                        if isinstance(reason, str)
                        else _expression(value.args[0])
                    )
                    continue
                if call in helpers:
                    pending.append(helpers[call])
                    continue
            fields = _fields(value)
            direction = _literal(fields.get("direction"))
            if direction in _DIRECTIONS:
                directions.add(direction)
            if _literal(fields.get("valid")) is False:
                reason = _literal(fields.get("feedback"))
                if isinstance(reason, str):
                    rules.append(reason)
                continue
            score = fields.get("score")
            if score is None or isinstance(score, ast.Constant) and score.value is None:
                continue
            if isinstance(score, ast.Name):
                score = names.get(score.id, score)
            if len(expressions) < 3:
                expressions.append(_expression(score))
    return list(dict.fromkeys(rules))[:10], list(dict.fromkeys(expressions)), directions


def _judge(fn, tree, entry, source):
    """Use the two rule functions rather than infer a score from wrapper plumbing."""
    if entry.endswith(":" + supplement.NAME) and supplement.MARKER in source:
        original, name, checker = supplement.split(source)
        original_tree = ast.parse(original)
        parent = next(
            (
                item
                for item in original_tree.body
                if isinstance(item, ast.FunctionDef) and item.name == name
            ),
            None,
        )
        if parent is None:
            raise ValueError
        rules, expressions, directions = _evaluation(parent, original_tree)
    elif entry == generated.ENTRY and generated.identified(
        {generated.FILENAME: source}
    ):
        checker, scorer, expected = generated.split(source)
        score_tree = ast.parse(scorer)
        _, terms, _ = _evaluation(score_tree.body[0], score_tree)
        expressions = ["逐例求和（" + " 或 ".join(terms) + "）"] if terms else []
        rules, directions = [], {expected}
    else:
        rules, expressions, directions = _evaluation(fn, tree)
        if entry != "evaluator.py:evaluate" or CHECK_MARKER not in source:
            return rules, expressions, directions
        checker = source.partition(CHECK_MARKER)[2]
    tree = ast.parse(checker)
    if not tree.body or not isinstance(tree.body[0], ast.FunctionDef):
        raise ValueError
    checks = [
        _expression(n.value)
        for n in _statements(tree.body[0])
        if isinstance(n, ast.Return) and n.value
    ]
    rules.append(
        "未满足用户规则 " + checks[0]
        if len(checks) == 1
        else "未通过 feasible(case, result) 的用户规则"
    )
    return rules, expressions, directions


def _guards(guards):
    if not isinstance(guards, dict):
        return {}
    return {k: v for k, v in guards.items() if _safe(k) and v in ("min", "max")}


def _structure(case: object, depth: int = 0) -> str:
    # Names of fields and container shapes only. Do not take examples or keys
    # from arbitrary nested dictionaries such as SKU-indexed histories.
    if isinstance(case, list):
        return (
            "[" + (_structure(case[0], depth + 1) if case and depth < 2 else "") + "]"
        )
    if isinstance(case, dict) and depth == 0:
        private = _PRIVATE | {"token", "password", "api_key", "secret", "access_token"}
        items = [
            f"{key} ({_structure(value, depth + 1)})"
            for key, value in islice(case.items(), 16)
            if isinstance(key, str)
            and key.isidentifier()
            and len(key) <= 40
            and key.casefold() not in private
            and _safe(key)
        ]
        return "、".join(items) or "dict"
    return type(case).__name__


def _solver_logic(tree: ast.Module, names: set):
    """Show concrete return expressions and decisions, not guessed algorithms."""
    for fn in tree.body:
        if not isinstance(fn, ast.FunctionDef) or fn.name not in names:
            continue
        returns = [
            _expression(n.value)
            for n in _statements(fn)
            if isinstance(n, ast.Return) and n.value is not None
        ]
        if returns:
            yield f"第 {fn.lineno} 行 · {fn.name} 返回 " + " 或 ".join(
                dict.fromkeys(returns[:3])
            )


def _delegations(fn: ast.FunctionDef, dependencies: list) -> dict:
    """Return calls to imported judges, also when assigned before returning."""
    names = {alias for _, _, alias in dependencies if alias}
    assigned, calls = {}, {}
    for node in sorted(_statements(fn), key=lambda x: x.lineno):
        if isinstance(node, ast.Assign):
            for target in node.targets:
                if isinstance(target, ast.Name):
                    assigned[target.id] = node.value
        elif isinstance(node, ast.Return):
            value = node.value
            if isinstance(value, ast.Name):
                value = assigned.get(value.id)
            if (
                isinstance(value, ast.Call)
                and (alias := _expression(value.func)) in names
            ):
                calls[alias] = _expression(value)
    return calls


def summarize(
    files: dict[str, str],
    config: dict,
    baseline: dict | None = None,
    *,
    development: list | None = None,
) -> dict:
    facts, sources, questions = [], {}, []

    def fact(source, text, kind="fact"):
        if text and len(facts) < 32:
            facts.append({"kind": kind, "source": source, "text": _clip(text, 420)})

    def ask(text, *options):
        if len(questions) < 2:
            questions.append({"text": text, "options": list(options)})

    def include(name, text):
        remaining = _TOTAL - sum(map(len, sources.values()))
        if remaining >= 32 and text:
            sources[name] = _clip(text, min(_FILE, remaining))

    try:
        reserved = (config.get("development"), config.get("test"))
        raw = {} if "rsi.json" in reserved else json.loads(files.get("rsi.json", "{}"))
    except (ValueError, RecursionError):
        raw = {}
        fact("rsi.json", "配置无法解析，请核对当前表单。", "conflict")
    if not isinstance(raw, dict):
        raw = {}
    excluded = {
        obj.get(k)
        for obj in (raw, config)
        for k in ("development", "test")
        if isinstance(obj.get(k), str)
    }

    def field(key):
        return _safe(config.get(key)).strip() or _safe(raw.get(key)).strip()

    def origin(key):
        return "rsi.json" if field(key) == _safe(raw.get(key)).strip() else "表单"

    description, goal, constraints, soft = map(
        field, ("description", "goal", "constraints", "soft")
    )
    if development and isinstance(development, list):
        fact(
            config.get("development") or "开发集",
            f"开发数据 · {len(development)} 条，首条结构 · {_structure(development[0])}",
        )
    for name, text in (("description", description), ("goal", goal)):
        fact(origin(name), text)
    direction = field("direction")
    guards = _guards(config.get("guards", raw.get("guards")))
    protected = [
        f"{k} {'不得增加' if v == 'min' else '不得降低'}" for k, v in guards.items()
    ]
    targets = config.get("targets")
    if isinstance(targets, list) and targets:
        fact("表单", "可修改范围 · " + "、".join(_safe(v) for v in targets))
    if protected:
        fact(
            "rsi.json" if guards == raw.get("guards") else "表单",
            "独立复评保护指标 · " + "、".join(protected),
        )

    # An explicit empty entry clears the selection, so do not read the old module.
    entry = _safe(config.get("entry", raw.get("entry", "algorithm.py:solve")))
    judge = _safe(
        config.get("evaluator", raw.get("evaluator", "evaluator.py:evaluate"))
    )
    solver, solver_fn = entry.split(":", 1) if ":" in entry else ("", "")
    evaluator, eval_fn = judge.split(":", 1) if ":" in judge else ("", "")
    queue = deque([(solver, solver_fn, "solve"), (evaluator, eval_fn, "judge")])
    visited = set()
    trees = {}
    logic = []
    delegated = False
    rules, expressions, directions = [], [], set()
    doc = ""
    while queue and len(visited) < 32:
        name, sought, role = queue.popleft()
        if (
            (name, sought, role) in visited
            or name in excluded
            or not _source_path(name)
            or name not in files
        ):
            continue
        visited.add((name, sought, role))
        try:
            if name not in trees:
                if len(trees) >= 16:
                    continue
                text = _safe(files[name])
                if not text:
                    fact(name, "源码为空或包含敏感内容，未提取。", "conflict")
                    continue
                include(name, text)
                trees[name] = ast.parse(text.removeprefix("\ufeff"))
            tree = trees[name]
            fn = next(
                (
                    n
                    for n in tree.body
                    if isinstance(n, ast.FunctionDef) and n.name == sought
                ),
                None,
            )
            is_entry = (name, sought) in ((solver, solver_fn), (evaluator, eval_fn))
            if not fn:
                if is_entry:
                    fact(name, "未定位到指定入口。", "conflict")
                continue
            if is_entry:
                annotation = f" → {_expression(fn.returns)}" if fn.returns else ""
                fact(
                    name,
                    f"第 {fn.lineno} 行 · {sought}({_expression(fn.args)}){annotation}",
                )
                note = ast.get_docstring(fn) or ast.get_docstring(tree)
                if note:
                    fact(name, note)
                    if name == solver:
                        doc = note
            references = _used_imports(tree, sought)
            dependencies = list(islice(_dependencies(name, files, references), 32))
            if role != "judge":
                for text in islice(_solver_logic(tree, references[0]), 4):
                    logic.append((name, text))
            delegated_names = {}
            if role == "judge":
                if is_entry and name == evaluator:
                    hints, terms, modes = _judge(fn, tree, judge, files[name])
                else:
                    hints, terms, modes = _evaluation(fn, tree)
                directions.update(modes)
                # A project may delegate the entire result to an imported judge.
                # Never describe that call as the numeric objective itself.
                delegated_names = _delegations(fn, dependencies)
                terms = [term for term in terms if term not in delegated_names.values()]
                if is_entry and name == evaluator:
                    rules, expressions = hints, terms
                else:
                    delegated = delegated or bool(terms)
                    if hints:
                        fact(
                            name, "评测器的拒绝提示 · " + "、".join(hints), "inference"
                        )
                    if terms:
                        fact(name, "评分表达式 · " + " 或 ".join(terms))
                if len(modes) == 1:
                    fact(name, "评测方向 · " + _DIRECTIONS[next(iter(modes))])
            for dest, symbol, alias in dependencies:
                if dest in excluded or not _source_path(dest):
                    continue
                task = "solve" if role == "solve" else "helper"
                if alias in delegated_names:
                    task = "judge"
                queue.append((dest, symbol, task))
                if len(logic) < 20:
                    target = dest + (":" + symbol if symbol else "")
                    logic.append((name, f"{sought} 依赖 {target}"))
        except (ValueError, SyntaxError, RecursionError, OverflowError):
            fact(name, "无法静态解析源码，请核对入口。", "conflict")

    if rules:
        summary = "评测器的拒绝提示包括" + "、".join(
            "「" + item.rstrip("。") + "」" for item in rules
        )
        fact(evaluator, summary, "inference")
        constraints = constraints or _clip(summary, 450)
    expression = " 或 ".join(expressions)
    if expression:
        fact(evaluator, "评分表达式 · " + expression)
    if not goal and (expressions or delegated):
        objective = expression if expressions else "评测器返回的主分"
        chosen = next(iter(directions)) if len(directions) == 1 else direction
        if chosen in _DIRECTIONS:
            goal = _DIRECTIONS[chosen] + " " + objective
            fact(evaluator, goal, "inference")

    if isinstance(baseline, dict):
        score = baseline.get("score")
        if (
            type(score) is float
            and math.isfinite(score)
            or type(score) is int
            and abs(score) < 2**53
        ):
            fact("基线", f"开发集评分 {score}")
        metrics = baseline.get("metrics")
        if isinstance(metrics, dict):
            values = [
                f"{key} = {v}"
                for key, v in islice(metrics.items(), 8)
                if _safe(key)
                and len(key) <= 64
                and type(v) in (int, float)
                and abs(v) <= 2**53 - 1
            ]
            if values:
                fact("基线", "辅助指标 · " + "、".join(values))
        if baseline.get("direction") in ("min", "max"):
            directions.add(baseline["direction"])
    old_direction = raw.get("direction")
    if old_direction in ("min", "max") and old_direction != direction:
        fact(
            "rsi.json",
            f"项目配置为{_DIRECTIONS[old_direction]}，与当前表单方向不同。",
            "conflict",
        )
    if directions and directions != {direction} and (direction or len(directions) > 1):
        preferred = next(iter(directions)) if len(directions) == 1 else direction
        options = list(_DIRECTIONS.values())
        if preferred == "max":
            options.reverse()
        fact(evaluator, "评测器或基线的评分方向与当前表单不一致。", "conflict")
        ask("主分按哪个方向优化？", *options)
    if raw:
        allowed = {
            key: _safe(raw.get(key))
            for key in (
                "title",
                "description",
                "goal",
                "direction",
                "entry",
                "evaluator",
            )
            if _safe(raw.get(key))
        }
        if _guards(raw.get("guards")):
            allowed["guards"] = _guards(raw["guards"])
        if allowed:
            include("rsi.json", json.dumps(allowed, ensure_ascii=False, indent=2))
    readme = next(
        (
            n
            for n in files
            if n.casefold() in ("readme.md", "readme.txt", "readme")
            and n not in excluded
        ),
        None,
    )
    if readme:
        notes = _safe(files[readme])
        include(readme, notes)
        paragraphs = [
            line.strip()
            for part in notes.split("\n\n")
            if (
                line := "\n".join(s for s in part.splitlines() if not s.startswith("#"))
            ).strip()
        ]
        if paragraphs:
            line = next(
                (
                    p
                    for p in paragraphs
                    if any(x in p for x in ("输出", "返回", ".solve(", "returns"))
                ),
                paragraphs[0],
            )
            fact(readme, line)
            doc = line
    if not description and doc:
        description = _clip(doc, 360)
    if not description and goal and solver in sources and evaluator in sources:
        description = f"用 {solver_fn} 生成候选结果，依据现有评测规则比较方案。"
        fact(solver, description, "inference")
    if not goal:
        ask(
            "如何计算主分？",
            "沿用已有评测器" if evaluator in sources else "补充评分规则",
            "手动填写目标",
        )
    if not constraints and evaluator not in sources:
        ask("哪些结果必须判为无效？", "补充约束", "没有额外约束")
    for filename, text in logic:
        fact(filename, text)
    if not _safe(config.get("constraints")):
        constraints = _clip(constraints, max(0, 990 - len(description)))
    return {
        "description": description,
        "goal": goal,
        "constraints": constraints,
        "soft": soft,
        "guards": guards,
        "facts": facts,
        "sources": sources,
        "questions": questions,
    }
