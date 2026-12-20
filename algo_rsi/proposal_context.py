"""Build the frozen, source-derived context shown before proposal authorization."""

import ast
import re
from copy import deepcopy
from pathlib import PurePosixPath

from algo_rsi.agent.provider import check_model_text

VERSION = 1
MAX_FACT_LENGTH = 220
SAFE_FIELD = re.compile(r"[A-Za-z_][A-Za-z0-9_-]{0,63}")


def _field(node):
    return (
        isinstance(node, ast.Constant)
        and isinstance(node.value, str)
        and SAFE_FIELD.fullmatch(node.value)
    )


class _Structural(ast.NodeTransformer):
    def visit_Constant(self, node):
        # Source literals can themselves contain data or credentials.
        if node.value is None or type(node.value) is bool:
            return node
        return ast.Name(id="VALUE", ctx=ast.Load())

    def visit_JoinedStr(self, node):
        node.values = [
            ast.Constant("VALUE")
            if isinstance(part, ast.Constant)
            else self.visit(part)
            for part in node.values
        ]
        return node

    def visit_Subscript(self, node):
        node.value = self.visit(node.value)
        if not _field(node.slice):
            node.slice = self.visit(node.slice)
        return node


def _expression(node):
    try:
        return ast.unparse(_Structural().visit(deepcopy(node)))[:MAX_FACT_LENGTH]
    except RecursionError:
        return "EXPRESSION"


def _signature(node):
    suffix = f" -> {_expression(node.returns)}" if node.returns else ""
    return (node.name + "(" + _expression(node.args) + ")" + suffix)[:MAX_FACT_LENGTH]


def _names(nodes):
    return {
        node.id
        for root in nodes
        for node in ast.walk(root)
        if isinstance(node, ast.Name)
    }


def _parents(tree):
    return {
        child: node for node in ast.walk(tree) for child in ast.iter_child_nodes(node)
    }


def _outer(node, parents):
    while node in parents:
        node = parents[node]
        yield node


_FUNCTION = (ast.FunctionDef, ast.AsyncFunctionDef)


def _owner(node, parents):
    return next(
        (parent for parent in _outer(node, parents) if isinstance(parent, _FUNCTION)),
        None,
    )


def _siblings(node, parents, *, previous):
    for parent in _outer(node, parents):
        for _, suite in ast.iter_fields(parent):
            if isinstance(suite, list) and node in suite:
                index = suite.index(node)
                yield from reversed(suite[:index]) if previous else suite[index + 1 :]
        if isinstance(parent, _FUNCTION):
            break
        node = parent


def _bound(statement):
    if isinstance(statement, ast.Assign):
        targets = statement.targets
    elif isinstance(statement, (ast.AnnAssign, ast.For)):
        targets = [statement.target]
    else:
        return set()
    return {
        part.id
        for target in targets
        for part in ast.walk(target)
        if isinstance(part, ast.Name) and isinstance(part.ctx, ast.Store)
    }


def _fields(tree):
    return _field_names(ast.walk(tree))


def _field_names(nodes):
    return {
        node.slice.value
        for node in nodes
        if isinstance(node, ast.Subscript) and _field(node.slice)
    }


def _structure(value, fields, depth=0):
    kind = type(value).__name__
    if depth >= 4:
        return kind
    if isinstance(value, dict):
        return {
            key: _structure(value[key], fields, depth + 1)
            for key in sorted(value.keys() & fields)[:12]
        } or kind
    if isinstance(value, list):
        # A bounded sample contributes only types and code-referenced field names.
        alternatives = []
        for item in value[:8]:
            shape = _structure(item, fields, depth + 1)
            if shape not in alternatives:
                alternatives.append(shape)
        return alternatives[:4]
    return kind


def upload(source, cases, kind):
    tree = ast.parse(source.removeprefix("\ufeff"))
    return _checked(
        {
            "version": VERSION,
            "input": {"format": kind, "structure": _structure(cases, _fields(tree))},
        }
    )


def _modules(node, caller):
    if isinstance(node, ast.Import):
        return [
            (alias.asname or alias.name.split(".")[0], alias.name, None)
            for alias in node.names
        ]
    if isinstance(node, ast.ImportFrom):
        package = PurePosixPath(caller).parent.parts
        base = ".".join(package[: len(package) + 1 - node.level]) if node.level else ""
        name = ".".join(part for part in (base, node.module) if part)
        return [(alias.asname or alias.name, name, alias.name) for alias in node.names]
    return []


def _module_resolver(files, entry):
    roots = ("", "src", PurePosixPath(entry).parent)

    def resolve(module):
        if not module:
            return None
        path = module.replace(".", "/")
        for root in roots:
            candidate = PurePosixPath(root) / path
            for name in (
                str(candidate / "__init__.py"),
                str(candidate.with_suffix(".py")),
            ):
                if name in files:
                    return name
        return None

    return resolve


def _reachable(files, roots, resolve):
    trees = {}
    pending = list(dict.fromkeys(roots))
    while pending and len(trees) < 32:
        path = pending.pop(0)
        if path in trees or path not in files:
            continue
        tree = trees[path] = ast.parse(files[path], filename=path)
        imports = _imports(files, path, ast.walk(tree), resolve)
        pending.extend(
            name for name, _ in imports.values() if name in files and name not in trees
        )
    return trees


def _scoped_nodes(body):
    """Walk statements executed here, without entering uncalled definitions."""
    pending = list(reversed(body))
    while pending:
        node = pending.pop()
        yield node
        if not isinstance(node, (*_FUNCTION, ast.ClassDef, ast.Lambda)):
            pending.extend(reversed(list(ast.iter_child_nodes(node))))


def _imports(sources, path, nodes, resolve):
    imports = {}
    for node in nodes:
        for local, module, member in _modules(node, path):
            related = resolve(module)
            if member:
                submodule = resolve(".".join(filter(None, (module, member))))
                if submodule:
                    imports[local] = (submodule if submodule in sources else None, None)
                    continue
            imports[local] = (
                related if related in sources else module if related is None else None,
                member,
            )
    return imports


def _call_target(call, path, imports, shadowed):
    function = call.func
    if isinstance(function, ast.Name) and function.id not in shadowed:
        return imports.get(function.id, (path, function.id))
    if isinstance(function, ast.Attribute) and isinstance(function.value, ast.Name):
        local = function.value.id
        if local not in shadowed and local in imports:
            related, member = imports[local]
            if member is None:
                return related, function.attr
    return None


def _relevant(sources, trees, modules, entry, selected, resolve):
    functions = {
        (path, node.name): node
        for path, tree in trees.items()
        for node in tree.body
        if isinstance(node, _FUNCTION)
    }
    pending = [entry]
    for path, spans in selected.items():
        tree = trees[path]
        parents = _parents(tree)
        for lower, upper, _ in spans:
            pending.extend(
                (path, owner)
                for owner in _region_owners(
                    _editable(tree, lower, upper), tree, parents
                )
            )
    visited = set()
    calls = []
    fields = set()
    while pending and len(visited) < 128:
        path, member = key = pending.pop(0)
        function = member if isinstance(member, _FUNCTION) else functions.get(key)
        if function is None or (path, function) in visited:
            continue
        visited.add((path, function))
        nodes = list(_scoped_nodes(function.body))
        imports = modules[path] | _imports(sources, path, nodes, resolve)
        shadowed = {
            node.arg for node in ast.walk(function.args) if isinstance(node, ast.arg)
        } | {
            node.id
            for node in nodes
            if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Store)
        }
        local_functions = {
            node.name: node for node in nodes if isinstance(node, _FUNCTION)
        }
        fields.update(_field_names(nodes))
        for node in nodes:
            if isinstance(node, ast.Call) and (
                target := _call_target(node, path, imports, shadowed)
            ):
                if isinstance(node.func, ast.Name) and node.func.id in local_functions:
                    target = (path, local_functions[node.func.id])
                callee_path, callee = target
                if (
                    callee := callee
                    if isinstance(callee, _FUNCTION)
                    else functions.get(target)
                ) is not None:
                    calls.append((path, node, callee_path, callee))
                    pending.append(target)
    return fields, calls


def _caller(call, parents):
    parent = _owner(call, parents)
    statement = next(
        (node for node in _outer(call, parents) if isinstance(node, ast.stmt)), None
    )
    names = _names(call.args)
    origins = []
    dependencies = set()
    for previous in _siblings(statement, parents, previous=True):
        bound = _bound(previous) & names
        if bound and isinstance(previous, (ast.Assign, ast.AnnAssign)):
            names -= bound
            origins.append(_expression(previous))
            dependencies.update(_names([previous]))
            if len(origins) == 4:
                break
    # Do not include the bodies of compound statements around a call.
    use = (
        statement
        if isinstance(statement, (ast.Assign, ast.AnnAssign, ast.Expr, ast.Return))
        else call
    )
    data = {"use": _expression(use)}
    if parent:
        data["in"] = _signature(parent)
    if origins:
        data["argumentOrigins"] = list(reversed(origins))
    value = statement and getattr(statement, "value", None)
    if isinstance(value, ast.Call) and isinstance(value.func, ast.Attribute):
        receiver = value.func.value
        if isinstance(receiver, ast.Name):
            use = next(
                (
                    node
                    for node in _siblings(statement, parents, previous=False)
                    if isinstance(node, (ast.Assign, ast.AnnAssign, ast.Return))
                    and receiver.id in _names([node])
                ),
                None,
            )
            if use:
                data["subsequentUse"] = _expression(use)
    return data, dependencies


def _editable(tree, lower, upper):
    return [
        node
        for node in ast.walk(tree)
        if isinstance(node, ast.stmt)
        and lower < node.lineno <= (node.end_lineno or node.lineno) <= upper
    ]


def _region_owners(editable, tree, parents):
    included = set(editable)
    owners = {
        owner
        for node in editable
        if (owner := _owner(node, parents)) and owner not in included
    } or {
        node for node in editable if isinstance(node, _FUNCTION) and node in tree.body
    }
    # The first four callers enter the signed plan. AST object identity varies
    # between processes, so visit selected functions in stable source order.
    return sorted(owners, key=lambda node: (node.lineno, node.col_offset))


def _region(path, lower, upper, tree, trees, modules, active_calls):
    parents = _parents(tree)
    editable = _editable(tree, lower, upper)
    owners = _region_owners(editable, tree, parents)
    owner = min(
        owners,
        key=lambda node: (node.end_lineno - node.lineno, node.lineno),
        default=None,
    )
    included = set(editable)
    signals = {"fields": sorted(_field_names(_scoped_nodes(editable)))[:20]}
    mentions = {path: _names(editable)}
    if owner:
        if owner not in included:
            signals["enclosingFunction"] = _signature(owner)
            first = min(
                (node for node in editable if _owner(node, parents) == owner),
                key=lambda node: node.lineno,
                default=None,
            )
            if first:
                names = set()
                previous_statements = list(_siblings(first, parents, previous=True))
                for statement in previous_statements:
                    names.update(_bound(statement))
                for parent in _outer(first, parents):
                    if parent == owner:
                        break
                    if isinstance(parent, ast.For):
                        names.update(_bound(parent))
                if names:
                    signals["precedingLocals"] = sorted(names)[:20]
            signals["fields"] = sorted(_field_names(_scoped_nodes(owner.body)))[:12]
        callers = []
        for caller_path, call, callee_path, callee in active_calls:
            if callee_path != path or callee != owner:
                continue
            if caller_path == path and lower < call.lineno <= upper:
                continue
            item, dependencies = _caller(call, _parents(trees[caller_path]))
            callers.append({"file": caller_path} | item)
            mentions.setdefault(caller_path, set()).update(
                dependencies | _names([call])
            )
            if len(callers) == 4:
                break
        if callers:
            signals["callers"] = callers
    dependencies = []
    for caller_path, names in mentions.items():
        for local, (related, member) in modules[caller_path].items():
            if local not in names:
                continue
            entry = {"name": local}
            if related in trees:
                entry["file"] = related
                function = next(
                    (
                        node
                        for node in trees[related].body
                        if isinstance(node, _FUNCTION) and node.name == member
                    ),
                    None,
                )
                if function:
                    entry["signature"] = _signature(function)
            elif related:
                entry["module"] = related
            dependencies.append(entry)
    if dependencies:
        signals["dependencies"] = dependencies[:8]
    if not signals["fields"]:
        del signals["fields"]
    return signals


def _checked(context):
    def strings(value):
        if isinstance(value, dict):
            for key, child in value.items():
                yield key
                yield from strings(child)
        elif isinstance(value, list):
            for child in value:
                yield from strings(child)
        elif isinstance(value, str):
            yield value

    check_model_text(strings(context))
    return context


def project(files, config, baseline):
    from algo_rsi.projects import child, scope

    selected = scope._chosen(files, config)
    entry = tuple(config["entry"].split(":"))
    protected = {
        config[key].split(":")[0] for key in ("evaluator", "development", "test")
    }
    sources = {
        path: source
        for path, source in files.items()
        if path.endswith(".py") and path not in protected
    }
    resolve = _module_resolver(files, entry[0])
    trees = _reachable(sources, [entry[0], *selected], resolve)
    modules = {
        path: _imports(sources, path, _scoped_nodes(tree.body), resolve)
        for path, tree in trees.items()
    }
    fields, calls = _relevant(sources, trees, modules, entry, selected, resolve)
    regions = {}
    for path, spans in selected.items():
        lines = files[path].splitlines()
        for lower, upper, key in spans:
            facts = _region(path, lower, upper, trees[path], trees, modules, calls)
            if "#block:" in key:
                first = next((line for line in lines[lower:upper] if line.strip()), "")
                indent = first[: len(first) - len(first.lstrip(" \t"))]
                facts["indentation"] = {
                    "spaces": indent.count(" "),
                    "tabs": indent.count("\t"),
                }
            if facts:
                regions[key] = facts
    data_path = config["development"]
    kind = PurePosixPath(data_path).suffix.lower()
    data = child._data(kind, files[data_path])
    context = {
        "version": VERSION,
        "input": {
            "format": kind.removeprefix("."),
            "structure": _structure(data, fields),
        },
        "regions": regions,
    }
    if config.get("searchGuards"):
        context["searchGuards"] = {
            name: {"direction": direction, "baseline": baseline["metrics"][name]}
            for name, direction in config["searchGuards"].items()
        }
    return _checked(context)
