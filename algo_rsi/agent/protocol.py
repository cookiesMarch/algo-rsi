"""Registered context and response contract. No CLI or filesystem access."""

import json
import re
from collections.abc import Iterable

from algo_rsi.limits import MAX_ATTEMPTS
from algo_rsi.problems import DEFAULT, Problem, resolve
from algo_rsi.rules import RuleError, apply_rule, render_rule

_SENSITIVE = re.compile(
    r"(?i)sk-|bearer|token|password|api[-_ ]?key|secret|[a-z0-9]{24}|密码|密钥|令牌|凭证"
)
_ATTEMPT_IDS = {f"P{i:02d}" for i in range(1, MAX_ATTEMPTS + 1)}
_FEEDBACK_LIMIT = 3


def with_failure(feedback: list[dict], attempt: str, verdict: str) -> list[dict]:
    """Retain the latest score and bound recent failed proposal context."""
    row = {"id": attempt, "error": verdict}
    if len(feedback) < _FEEDBACK_LIMIT:
        return [*feedback, row]
    recent = feedback[-(_FEEDBACK_LIMIT - 1) :] + [row]
    if "error" not in feedback[0]:
        recent[0] = feedback[0]
    return recent


def _plain(text: object) -> bool:
    return (
        isinstance(text, str)
        and bool(text.strip())
        and re.fullmatch(
            r"[\u4e00-\u9fffA-Za-z0-9 ，。！？、；：‘’“”（）《》,.!?()%+*=－-]{1,160}",
            text,
        )
        is not None
        and not _SENSITIVE.search(text)
    )


def _unique(pairs: list[tuple[str, object]]) -> dict:
    data = dict(pairs)
    if len(pairs) != len(data):
        raise ValueError("duplicate_field")
    return data


def decode_proposal(
    text: str, *, scenario: str = DEFAULT, seen: Iterable[object] = ()
) -> dict:
    """Validate the exact final assistant message before retaining its text."""
    if not isinstance(text, str) or len(text) > 8192:
        raise RuleError("invalid_response")
    try:
        response = json.loads(text, object_pairs_hook=_unique)
    except (ValueError, RecursionError):
        raise RuleError("invalid_response") from None
    if (
        not isinstance(response, dict)
        or response.keys() != {"hypothesis", "rule"}
        or not _plain(response["hypothesis"])
    ):
        raise RuleError("invalid_response")
    baseline = resolve(scenario).adapter.BASELINE_RULE
    apply_rule(
        render_rule(baseline, scenario=scenario),
        baseline,
        response["rule"],
        scenario=scenario,
        seen=seen,
    )
    return response


def _metrics(values: dict, problem: Problem) -> None:
    for key, pair in values.items():
        if key not in problem.metric_types or type(pair) is not list or len(pair) != 2:
            raise ValueError("invalid_metrics")
        types = problem.metric_types[key]
        if not all(type(n) in types and 0 <= n <= 1_000_000_000 for n in pair):
            raise ValueError("invalid_metrics")


def _check_feedback(feedback: list[dict], problem: Problem) -> None:
    if type(feedback) is not list or len(feedback) > _FEEDBACK_LIMIT:
        raise ValueError("invalid_feedback")
    seen = set()
    for item in feedback:
        if not isinstance(item, dict) or "id" not in item:
            raise ValueError("invalid_feedback")
        row = item.copy()
        key = row.pop("id", None)
        if not isinstance(key, str) or key not in _ATTEMPT_IDS or key in seen:
            raise ValueError("invalid_feedback_id")
        seen.add(key)
        field = "error" if "error" in row else "reason"
        code = row.pop(field, None)
        if (
            not isinstance(code, str)
            or not re.fullmatch(r"[a-z][a-z0-9_]{0,39}", code)
            or _SENSITIVE.search(code)
        ):
            raise ValueError("invalid_feedback_code")
        if "rule" in row:
            render_rule(row.pop("rule"), scenario=problem.id)
        if "case" in row:
            case = row.pop("case")
            if case not in [
                f"dev-{n:02d}" for n in range(1, len(problem.adapter.DEV_SEEDS) + 1)
            ]:
                raise ValueError("invalid_case")
        if "totals" in row:
            totals = row.pop("totals")
            if not isinstance(totals, dict):
                raise ValueError("invalid_metrics")
            _metrics(totals, problem)
        _metrics(row, problem)


def build_prompt(
    *,
    parent: str,
    incumbent: str,
    parent_rule: object,
    remaining: int,
    feedback: list[dict],
    suggestion: str = "",
    scenario: str = DEFAULT,
) -> str:
    """Construct the complete deterministic stdin. The last line is JSON."""
    for sha in (parent, incumbent):
        if not isinstance(sha, str) or not re.fullmatch(r"[a-f0-9]{40}", sha):
            raise ValueError("invalid_sha")
    if type(remaining) is not int or not 1 <= remaining <= MAX_ATTEMPTS:
        raise ValueError("invalid_budget")
    if suggestion != "" and (
        not _plain(suggestion)
        or re.search(
            r"(?i)测试|评测|裁判|留出|预算|指令|工具|文件|协议|种子|约束|test|holdout|budget|seed|tool|protocol|constraint",
            suggestion,
        )
    ):
        raise ValueError("invalid_suggestion")
    problem = resolve(scenario)
    _check_feedback(feedback, problem)
    context = {
        "parent": parent,
        "incumbent": incumbent,
        "target": problem.function.name,
        "source": render_rule(parent_rule, scenario=scenario),
        "parent_rule": parent_rule,
        "feedback": feedback,
        "remaining": remaining,
        "suggestion": suggestion,
    }
    return (
        problem.adapter.INSTRUCTIONS
        + "\n"
        + json.dumps(
            context,
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
            allow_nan=False,
        )
    )
