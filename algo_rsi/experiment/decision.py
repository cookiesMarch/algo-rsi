"""Only a strict development winner can enter the paired holdout."""

from hashlib import sha256

from algo_rsi.problems import DEFAULT, resolve


def assess(
    baseline: dict,
    candidate: dict,
    seeds: list[int],
    regression: dict,
    *,
    scenario: str = DEFAULT,
) -> dict:
    return resolve(scenario).adapter.assess(baseline, candidate, seeds, regression)


def freeze(base: str, winner: dict, at: str) -> dict:
    trial = winner["trial"]
    return {
        "base": base,
        "frozen": trial["sha"],
        "id": winner["id"],
        "at": at,
        "patchSha256": sha256(trial["patch"].encode()).hexdigest(),
    }
