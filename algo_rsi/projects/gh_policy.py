"""Validate GH1000 policies against the fixed five-function expression grammar."""

import ast
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[2] / "examples" / "gh1000-b"
_LIMITS = {
    "IteratedLocalSearchParams": {
        "history_length": (int, 1, 10_000),
        "num_iters_no_improvement": (int, 1, 1_000_000),
        "exhaustive_on_best": (bool, 0, 1),
    },
    "NeighbourhoodParams": {
        "num_neighbours": (int, 1, 250),
        "weight_wait_time": (float, 0, 10),
        "symmetric_proximity": (bool, 0, 1),
    },
    "PerturbationParams": {
        "min_perturbations": (int, 0, 250),
        "max_perturbations": (int, 0, 250),
    },
}
_PARAMETERS = {
    "ils": "IteratedLocalSearchParams",
    "neighbourhood": "NeighbourhoodParams",
    "perturbation": "PerturbationParams",
}
_ARITHMETIC = (ast.Add, ast.Sub, ast.Mult, ast.Div, ast.FloorDiv, ast.Mod)
_RELATIONS = (ast.Eq, ast.NotEq, ast.Lt, ast.LtE, ast.Gt, ast.GtE)
_COUNTERS = {"stale", "iteration"}
_COSTS = {"candidate_cost", "current_cost", "history_cost"}


def _same(left, right):
    return ast.dump(left) == ast.dump(right)


def _call(node, name):
    return isinstance(node, ast.Call) and _same(node.func, ast.Name(name, ast.Load()))


def _keywords(node, name):
    if not _call(node, name) or node.args:
        raise ValueError(f"策略必须使用 {name} 的具名参数")
    keywords = {kw.arg: kw.value for kw in node.keywords}
    if None in keywords or len(keywords) != len(node.keywords):
        raise ValueError("策略不可展开或重复参数")
    return keywords


def _configure(node):
    params = _keywords(node, "SolveParams")
    if set(params) != _PARAMETERS.keys():
        raise ValueError("参数区须提供 ils、neighbourhood 和 perturbation")
    for key, constructor in _PARAMETERS.items():
        values = _keywords(params[key], constructor)
        if key == "ils":
            observer = values.pop("callbacks", None)
            if observer is None or not _same(
                observer, ast.Name("observer", ast.Load())
            ):
                raise ValueError("计时回调须保持 callbacks=observer")
        for name, expression in values.items():
            bounds = _LIMITS[constructor].get(name)
            if bounds is None or not isinstance(expression, ast.Constant):
                raise ValueError("参数区只允许登记参数及字面量")
            kind, lower, upper = bounds
            value = expression.value
            kinds = (float, int) if kind is float else (kind,)
            if type(value) not in kinds or not lower <= value <= upper:
                raise ValueError("策略参数超出安全范围")


def _numeric(node, names, *, restart=False):
    if isinstance(node, ast.Name):
        return node.id in names
    if isinstance(node, ast.Constant):
        return type(node.value) in (int, float) and abs(node.value) <= 10**9
    if isinstance(node, ast.UnaryOp):
        return isinstance(node.op, (ast.UAdd, ast.USub)) and _numeric(
            node.operand, names, restart=restart
        )
    if isinstance(node, ast.BinOp):
        return isinstance(node.op, _ARITHMETIC) and all(
            _numeric(expr, names, restart=restart) for expr in (node.left, node.right)
        )
    if isinstance(node, ast.IfExp):
        return _predicate(node.test, names, restart=restart) and all(
            _numeric(expr, names, restart=restart) for expr in (node.body, node.orelse)
        )
    return restart and _same(
        node, ast.parse("params.num_iters_no_improvement", mode="eval").body
    )


def _predicate(node, names, *, restart=False):
    if isinstance(node, ast.Constant):
        return type(node.value) is bool
    if isinstance(node, ast.Compare):
        return all(isinstance(op, _RELATIONS) for op in node.ops) and all(
            _numeric(expr, names, restart=restart)
            for expr in (node.left, *node.comparators)
        )
    if isinstance(node, ast.BoolOp):
        return all(_predicate(expr, names, restart=restart) for expr in node.values)
    if isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.Not):
        return _predicate(node.operand, names, restart=restart)
    if isinstance(node, ast.IfExp):
        return all(
            _predicate(expr, names, restart=restart)
            for expr in (node.test, node.body, node.orelse)
        )
    return False


def _operator_filter(node):
    support = ast.parse("op.supports(data)", mode="eval").body
    label = ast.parse("op.__name__", mode="eval").body
    return _same(node, support) or (
        isinstance(node, ast.BoolOp)
        and isinstance(node.op, ast.And)
        and _same(node.values[0], support)
        and all(
            isinstance(expr, ast.Compare)
            and _same(expr.left, label)
            and len(expr.ops) == 1
            and isinstance(expr.ops[0], (ast.In, ast.NotIn))
            and isinstance(expr.comparators[0], (ast.Tuple, ast.List))
            and all(
                isinstance(item, ast.Constant)
                and type(item.value) is str
                and item.value.isidentifier()
                for item in expr.comparators[0].elts
            )
            for expr in node.values[1:]
        )
    )


def _operators(node):
    if (
        not isinstance(node, ast.ListComp)
        or not _same(node.elt, ast.Name("op", ast.Load()))
        or len(node.generators) != 1
    ):
        return False
    (generator,) = node.generators
    return (
        not generator.is_async
        and _same(generator.target, ast.Name("op", ast.Store()))
        and _same(generator.iter, ast.parse("params.operators", mode="eval").body)
        and bool(generator.ifs)
        and all(_operator_filter(condition) for condition in generator.ifs)
    )


def _solution(node):
    if isinstance(node, ast.IfExp):
        return _predicate(node.test, _COUNTERS) and all(
            _solution(expr) for expr in (node.body, node.orelse)
        )
    return isinstance(node, ast.Name) and node.id in {"current", "best"}


def _search(node):
    if isinstance(node, ast.IfExp):
        return _predicate(node.test, _COUNTERS) and all(
            _search(expr) for expr in (node.body, node.orelse)
        )
    return (
        _call(node, "local_search")
        and len(node.args) == 2
        and _solution(node.args[0])
        and _same(node.args[1], ast.Name("costs", ast.Load()))
        and len(node.keywords) == 1
        and node.keywords[0].arg == "exhaustive"
        and _predicate(node.keywords[0].value, _COUNTERS)
    )


def validate(source: str) -> None:
    """Accept only the shipped module with bounded expressions in its five returns."""
    if not isinstance(source, str) or len(source) > 20_000 or "\x00" in source:
        raise ValueError("策略源码无效")
    try:
        tree = ast.parse(source)
    except (SyntaxError, RecursionError, ValueError):
        raise ValueError("策略源码语法错误") from None
    if sum(1 for _ in ast.walk(tree)) > 512:
        raise ValueError("策略表达式超出复杂度限制")
    scaffold = ast.parse((_ROOT / "policy.py").read_text(encoding="utf-8"))
    expressions = {}
    for node in tree.body:
        if isinstance(node, ast.FunctionDef):
            if len(node.body) != 1 or not isinstance(node.body[0], ast.Return):
                raise ValueError("每个策略块只允许一个 return 表达式")
            expressions[node.name] = node.body[0].value
            node.body = [ast.Pass()]
    for node in scaffold.body:
        if isinstance(node, ast.FunctionDef):
            node.body = [ast.Pass()]
    if not _same(tree, scaffold):
        raise ValueError("不可修改策略入口、导入或块外代码")
    _configure(expressions["configure"])
    if not (
        _operators(expressions["operators"])
        and _predicate(expressions["restart"], _COUNTERS, restart=True)
        and _search(expressions["explore"])
        and _predicate(expressions["accept"], _COUNTERS | _COSTS)
    ):
        raise ValueError("搜索、邻域、重启或接受表达式不在受控策略范围内")
