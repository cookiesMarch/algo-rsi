"""Deterministic allocation and instructions for E3's proposal tasks."""

import ast
from collections.abc import Mapping
from random import Random
from textwrap import dedent

REFERENCE_BASELINE = (
    "The initial implementation and parent are workable references and the frozen "
    "baseline is the comparison point. Within authorized regions you may replace "
    "the algorithm family, data representations, operators and search flow. "
    "Preserve exposed interfaces, fixed evaluation rules, hard constraints and resource limits."
)

SUGGESTIONS = {
    "deepen": "Develop a promising mechanism further and test a concrete improvement hypothesis.",
    "innovation": "Design a materially different operator, representation or search structure.",
    "combination": "Use evidence from complementary branches to design and test a coherent combination.",
    "independent": (
        "Start from the problem, interfaces and constraints. Choose your own algorithm "
        "and write complete replacements for the regions you change. The existing implementation "
        "is secondary reference material where needed to preserve a partial-region contract."
    ),
}
_ALLOCATION = (
    ["deepen"] * 8 + ["innovation"] * 5 + ["combination"] * 3 + ["independent"] * 4
)


def task_for(seed: int, attempt: int) -> str:
    if attempt < 1:
        raise ValueError("attempt must start at 1")
    block, index = divmod(attempt - 1, len(_ALLOCATION))
    order = _ALLOCATION.copy()
    Random(f"design:{seed}:{block}").shuffle(order)
    if block == 0:
        first = order.index("deepen")
        order[0], order[first] = order[first], order[0]
    return order[index]


def independent_regions(regions: Mapping[str, str]) -> dict[str, str]:
    """Keep callable signatures in whole regions without showing their bodies."""
    return {
        key: source if "#block:" in key else _signatures(source)
        for key, source in regions.items()
    }


def _signatures(source: str) -> str:
    tree = ast.parse(dedent(source))
    declarations = []
    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            prefix = "async " if isinstance(node, ast.AsyncFunctionDef) else ""
            returns = " -> " + ast.unparse(node.returns) if node.returns else ""
            declarations.append(
                f"{prefix}def {node.name}({ast.unparse(node.args)}){returns}: ..."
            )
        elif isinstance(node, ast.ClassDef):
            declarations.append(f"class {node.name}: ...")
    return "\n".join(declarations)


def contract_only(
    context: dict, regions: Mapping[str, str], entry: str
) -> tuple[dict, dict]:
    """Keep visible interfaces of partial edits. Strip implementation hints for a fresh design."""
    path, _, name = entry.partition(":")
    readonly = context.get("readOnly", {})
    contracts = {k: readonly[k] for k in ("input", "searchGuards") if k in readonly}
    stubs = {}
    for key, source in regions.items():
        filename, _, selector = key.partition("#")
        if selector == "module":
            stubs[key] = ""
            if filename == path:
                for node in ast.parse(source).body:
                    if (
                        isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
                        and node.name == name
                    ):
                        stubs[key] = _signatures(ast.unparse(node))
                        break
        else:
            # A block or a single callable is constrained by the frozen caller.
            stubs[key] = (
                source if selector.startswith("block:") else _signatures(source)
            )
            facts = readonly.get("regions", {}).get(key)
            if facts:
                contracts.setdefault("regions", {})[key] = facts
    policy = context["qualitySearch"]
    return {
        "id": context["id"],
        "readOnly": contracts,
        "qualitySearch": {
            k: policy[k]
            for k in ("version", "explorationType", "guidance", "baselineScore")
            if k in policy
        },
    }, stubs
