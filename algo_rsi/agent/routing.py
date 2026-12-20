"""One replayable model choice per admitted OpenEvolve proposal."""

import re
from hashlib import sha256
from secrets import randbits

from .provider import ProposalProvider

ENV = "ALGO_RSI_PROPOSAL_MODELS"
LEGACY_MODEL = "gpt-6.2-sol"
DEFAULT = "gpt-6.1-terra:90,gpt-6.2-sol:10"
_ERROR = f"提案模型配置无效，请检查服务端 {ENV}"
Providers = dict[str, ProposalProvider]


def policy(name, seed, weights):
    if name == "codex":
        return {"version": 1, "seed": seed, "weights": weights}
    return {"version": 2, "provider": name, "seed": seed, "weights": weights}


def provider_of(policy):
    return policy.get("provider", "codex")


def validate(policy: dict) -> None:
    qoder = isinstance(policy, dict) and policy.get("provider") == "qoder"
    required = {"version", "seed", "weights"}
    pattern = r"gpt-[a-z0-9][a-z0-9.-]{0,39}"
    if qoder:
        from .qoder import MODEL_PATTERN

        required.add("provider")
        pattern = MODEL_PATTERN
    if (
        not isinstance(policy, dict)
        or policy.keys() != required
        or type(policy["version"]) is not int
        or policy["version"] != (2 if qoder else 1)
        or type(policy["seed"]) is not int
        or not 0 <= policy["seed"] < 2**32
        or not isinstance(policy["weights"], dict)
        or not 1 <= len(policy["weights"]) <= 16
    ):
        raise ValueError(_ERROR)
    for name, weight in policy["weights"].items():
        if (
            not isinstance(name, str)
            or not re.fullmatch(pattern, name)
            or type(weight) is not int
            or not 1 <= weight <= 1_000_000
        ):
            raise ValueError(_ERROR)


def snapshot() -> dict:
    """Read once on the host, before confirmation. Never consult env on replay."""
    from .settings import current

    selected = current()
    return policy(selected.provider, randbits(32), selected.weights)


def parse_weights(value):
    items = value.split(",")
    weights = {}
    for item in items:
        name, sep, raw = item.strip().partition(":")
        if not sep and len(items) == 1:
            raw = "1"
        if name in weights or not re.fullmatch("[1-9][0-9]{0,6}", raw):
            raise ValueError(_ERROR)
        weights[name] = int(raw)
    return weights


def pick(policy: dict, attempt: int) -> str:
    """Weighted v1. Stable across JSON key ordering and independent of island RNG."""
    validate(policy)
    if type(attempt) is not int or attempt < 1:
        raise ValueError("invalid_attempt")
    weights = policy["weights"]
    draw = sha256(f"{policy['seed']}:{attempt}".encode()).digest()
    offset = int.from_bytes(draw, "big") % sum(weights.values())
    for name, weight in sorted(weights.items()):
        if offset < weight:
            return name
        offset -= weight
    raise AssertionError("invalid_model_draw")


def for_grant(agents: Providers | ProposalProvider, grant: dict) -> ProposalProvider:
    # Keep the injected single-provider interface for offline project harnesses.
    if isinstance(agents, dict):
        return agents[grant["requestedModel"]]
    if "requestedModel" in grant:
        raise ValueError("missing_model_provider")
    return agents
