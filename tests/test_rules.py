import importlib.util

import pytest

from algo_rsi.rules import BASELINE_RULE, RuleError, apply_rule, render_rule

BASE = """def priority(cost: float, second: float, demand: int, due: int) -> float:
    return second - cost
"""


def test_exact_baseline():
    assert render_rule(BASELINE_RULE) == BASE


def test_render_changes_only_return_preserving_grouping(tmp_path):
    tree = ["max", ["-", "due", ["+", "cost", -1.5]], ["*", 2, "demand"]]
    source = render_rule(tree)
    assert source == BASE.replace(
        "second - cost", "max(due - (cost + (-1.5)), 2 * demand)"
    )
    path = tmp_path / "priority.py"
    path.write_text(source)
    spec = importlib.util.spec_from_file_location("priority", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    assert module.priority(4, 8, 1, 10) == 7.5


FULL = ["min", ["+", "due", 100], ["-", "cost", -100]]
MAX_RULE = ["*", FULL, FULL]


def test_accepts_fifteen_nodes_and_depth_five():
    render_rule(MAX_RULE)
    render_rule(["+", 1, ["+", 1, ["+", 1, ["+", 1, "due"]]]])


@pytest.mark.parametrize(
    "rule",
    [
        True,
        None,
        {},
        "vehicles",
        "demand\n    import sys",
        ["-", 0],
        ["*", 1, 2, 3],
        ["/", 1, 2],
        [[], 1, 1],
        float("nan"),
        float("inf"),
        float("-inf"),
        100.1,
        -101,
        10**400,
        ["+", MAX_RULE, 0],
        ["+", 1, ["+", 1, ["+", 1, ["+", 1, ["+", 1, 2]]]]],
    ],
)
def test_rejects_invalid_or_out_of_bounds_trees(rule):
    with pytest.raises(RuleError):
        render_rule(rule)


def test_apply_checks_entire_parent_and_prevents_repeats():
    candidate = ["-", "due", 1]
    updated = apply_rule(BASE, BASELINE_RULE, candidate)
    assert updated == BASE.replace("second - cost", "due - 1")
    for original in (BASE + "# edited", BASE + BASE, BASE.replace("\n", "\r\n")):
        with pytest.raises(RuleError, match="source_drift"):
            apply_rule(original, BASELINE_RULE, candidate)
    for repeat in (candidate, BASELINE_RULE, ["-", "due", 1.0], "demand"):
        with pytest.raises(RuleError, match="duplicate"):
            apply_rule(updated, candidate, repeat, seen=["demand"])
