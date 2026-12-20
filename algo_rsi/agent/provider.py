"""A provider is injected by the host. Browser requests cannot pick an executable."""

import re
from collections.abc import Callable
from typing import NotRequired, Protocol, TypedDict

from .codex import CodexAgent, normalize_usage


class Receipt(TypedDict):
    provider: NotRequired[str]
    prompt: str
    prompt_sha256: str
    requested_model: str | None
    model: str | None
    usage: dict | None
    response: dict | None
    response_text: str | None
    elapsed_ms: int
    status: str


class ProposalProvider(Protocol):
    def request(self, prompt: str, decode: Callable[[str], dict]) -> Receipt:
        """Exactly one bounded CLI invocation. Report failures, including timeout, without retry."""
        ...


def codex(model: str, *, timeout: float = 90) -> ProposalProvider:
    return CodexAgent(model=model, timeout=timeout, output_limit=768 * 1024)


def check_model_text(values):
    if any(
        re.search(
            r"(?i)-----BEGIN .*PRIVATE KEY|(?:sk-[a-z0-9_-]{16,}|(?:api_key|password|token)\s*[:=]\s*['\"]?\S{8,})|/(?:Users|home)/[^/\s]+/",
            text,
        )
        for text in values
    ):
        raise ValueError("请从发送给模型的内容中移除可能的凭据或本机路径")


def matches_model(
    receipt: dict, expected: str, *, strict: bool = False, provider: str = "codex"
) -> bool:
    """Preserve a rejected model mismatch as evidence, never as a candidate."""
    if (
        provider not in ("codex", "qoder")
        or receipt.get("provider", "codex") != provider
    ):
        return False
    pattern = r"gpt-[a-z0-9.-]{1,40}"
    if provider == "qoder":
        from .qoder import MODEL_PATTERN

        pattern = MODEL_PATTERN
    if strict:
        # New journals keep explicit nulls when Codex did not report these fields.
        try:
            if (
                "model" not in receipt
                or normalize_usage(receipt["usage"]) != receipt["usage"]
                or type(receipt["elapsed_ms"]) is not int
                or receipt["elapsed_ms"] < 0
            ):
                return False
        except (ValueError, KeyError):
            return False
    if receipt.get("requested_model") != expected:
        return False
    actual = receipt.get("model")
    if actual in (None, expected):
        return True
    info = receipt.get("diagnostic")
    return bool(
        receipt.get("status") == "cli_error"
        and isinstance(info, dict)
        and isinstance(info.get("event"), str)
        and info["event"].endswith("/model_mismatch")
        and isinstance(actual, str)
        and re.fullmatch(pattern, actual)
        and receipt.get("response") is None
        and receipt.get("response_text") is None
    )
