"""The single-return expression language shared by registered projects."""

from collections.abc import Iterable

from algo_rsi.problems import DEFAULT, resolve

# Preserve the original public constant for historical consumers.
BASELINE_RULE = resolve(DEFAULT).adapter.BASELINE_RULE


class RuleError(ValueError):
    """Invalid or inapplicable proposal."""


def render_rule(rule: object, *, scenario: str = DEFAULT) -> str:
    problem = resolve(scenario)
    inputs = {arg.arg for arg in problem.function.args.args}
    nodes = 0

    def expression(node: object, depth: int, *, operand: bool = False) -> str:
        nonlocal nodes
        nodes += 1
        if nodes > 15 or depth > 5:
            raise RuleError("invalid_rule")
        if type(node) is str and node in inputs:
            return node
        if type(node) in (float, int) and -100 <= node <= 100:
            literal = str(node)
            return f"({literal})" if literal.startswith("-") else literal
        if type(node) is not list or len(node) != 3 or type(node[0]) is not str:
            raise RuleError("invalid_rule")
        op, left, right = node
        if op in ("min", "max"):
            return (
                f"{op}({expression(left, depth + 1)}, {expression(right, depth + 1)})"
            )
        if op not in ("+", "-", "*"):
            raise RuleError("invalid_rule")
        lhs = expression(left, depth + 1, operand=True)
        rhs = expression(right, depth + 1, operand=True)
        value = f"{lhs} {op} {rhs}"
        return f"({value})" if operand else value

    return f"{problem.adapter.SIGNATURE}\n    return {expression(rule, 1)}\n"


def apply_rule(
    source: str,
    parent_rule: object,
    rule: object,
    *,
    scenario: str = DEFAULT,
    seen: Iterable[object] = (),
) -> str:
    """Return the replacement file only if the exact parent matches."""
    if source != render_rule(parent_rule, scenario=scenario):
        raise RuleError("source_drift")
    candidate = render_rule(rule, scenario=scenario)
    if (
        rule == parent_rule
        or rule == resolve(scenario).adapter.BASELINE_RULE
        or rule in seen
    ):
        raise RuleError("duplicate")
    return candidate
