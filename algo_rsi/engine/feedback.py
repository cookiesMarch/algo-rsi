"""Backward compatible helpers for direct engine callers."""

from algo_rsi.problems import DEFAULT, resolve


def check_development(
    result: dict, *, scenario: str = DEFAULT, dataset: list[dict] | None = None
) -> None:
    seeds = tuple(resolve(scenario).adapter.DEV_SEEDS)
    if dataset is not None:
        if [case["instance"] for case in result["cases"]] != dataset:
            raise ValueError("unexpected_dataset")
        seeds = seeds[: len(dataset)]
    if tuple(case["seed"] for case in result["cases"]) != seeds:
        raise ValueError("development_only")


def feedback_for(
    attempt_id: str,
    rule: object,
    before: dict,
    after: dict,
    *,
    scenario: str = DEFAULT,
    dataset: list[dict] | None = None,
) -> dict:
    check_development(before, scenario=scenario, dataset=dataset)
    check_development(after, scenario=scenario, dataset=dataset)
    return resolve(scenario).adapter.feedback_for(attempt_id, rule, before, after)
