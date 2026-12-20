"""Add a guarded run callback without rewriting the existing project scorer."""

import ast
import textwrap

from . import generated
from .scope import check

MARKER = "\n# Algo RSI supplementary feasibility rule v1\n"
NAME = "rsi_checked_evaluation"


def identified(files, cfg):
    path, _, name = cfg.get("evaluator", "").partition(":")
    return name == NAME and MARKER in files.get(path, "")


def split(source):
    # Only edit a wrapper we can reconstruct byte for byte.
    base, _, wrapper = source.partition(MARKER)
    prefix, _, tail = _TEMPLATE.partition("@checker@")
    until, _, after = tail.partition("@original@")
    before, found, rest = wrapper.rpartition(until)
    check(
        found and before.startswith(prefix) and rest.endswith(after),
        "追加检查结构已变，请核对评测器",
    )
    original = rest.removesuffix(after)
    checker = textwrap.dedent(before.removeprefix(prefix))
    check(compose(base, original, checker) == source, "追加检查已被修改")
    return base, original, checker


def compose(source, original, checker):
    generated._rule(checker, "feasible")
    check(
        original.isidentifier() and NAME not in source and MARKER not in source,
        "该评测器已有追加检查，请修改原检查或复用",
    )
    check(not any(x in checker for x in (MARKER, "_rsi_parent")), "检查器含保留名称")
    # Names of the original module, including its own evaluate(), remain intact.
    wrapper = _TEMPLATE.replace("@original@", original).replace(
        "@checker@", textwrap.indent(checker.rstrip(), "    ")
    )
    code = source + MARKER + wrapper
    try:
        compile(ast.parse(code), "<checked evaluation>", "exec")
    except SyntaxError:
        raise ValueError("无法组合原评测和新检查，请核对代码") from None
    return code


_TEMPLATE = """def rsi_checked_evaluation(run, data):
    from copy import deepcopy
@checker@
    flags = []

    def guarded(payload):
        result = run(payload)
        flags.append(False)
        verdict = feasible(deepcopy(payload), deepcopy(result))
        if type(verdict) is not bool:
            raise ValueError("feasible must return bool")
        flags[-1] = verdict
        return result

    output = @original@(guarded, data)
    proof = output.setdefault("artifacts", {}).get("feasibility")
    passed = bool(flags) and all(flags)
    if isinstance(proof, dict) and proof.get("checked") is True:
        passed = passed and proof.get("passed") is True
        output["artifacts"]["originalFeasibility"] = proof
    output["artifacts"]["feasibility"] = {"checked": True, "passed": passed}
    if not passed:
        output.update(valid=False, score=None, feedback="未通过追加的可行性检查")
    return output
"""
