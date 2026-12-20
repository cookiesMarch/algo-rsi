"""Select an isolated GH1000 runner from the registered project, not user input."""

from algo_rsi.limits import MAX_SEARCH_CALLS

from . import gh_b, gh_c, gh_distance, gh_e


def registered(files, config, *, development_only=False):
    if config.get("direction") == "min":
        for study in (gh_e, gh_distance.B, gh_distance.C):
            if study.matches(files, config, development_only=development_only):
                return study
        return None
    if gh_c.matches(files, config, development_only=development_only):
        return gh_c
    if gh_b._matches(files, config, development_only=development_only):
        return gh_b
    return None


def distance(study):
    return full(study) or isinstance(study, gh_distance.Study)


def alns(study):
    return full(study) or study is gh_c or study is gh_distance.C


def full(study):
    return study is gh_e


def iteration_cap(study):
    if full(study):
        return gh_e.MAX_ITERATIONS
    if distance(study):
        return gh_distance.MAX_ITERATIONS
    return gh_c.MAX_ITERATIONS if study is gh_c else None


def call_cap(files, config, study):
    if full(study):
        return gh_e.MAX_CALLS
    if distance(study) and study.original(files, config):
        return gh_distance.MAX_CALLS
    if study is gh_c and gh_c.original(files, config):
        return gh_c.MAX_CALLS
    return MAX_SEARCH_CALLS


def guard_definitions(study):
    """Mirror the indexed per-case metrics emitted by the registered batch judge."""
    if not any(
        study is known for known in (gh_e, gh_distance.B, gh_distance.C, gh_b, gh_c)
    ):
        return {}
    count = study.SPEC["stages"][-1]
    return {
        f"vehicles{i}": {
            "label": "车次",
            "group": "vehicles",
            "scope": "instance",
            "index": i,
            "count": count,
            "source": "登记评测器 · 逐例车辆数",
        }
        for i in range(1, count + 1)
    }
