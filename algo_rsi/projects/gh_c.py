"""Registration and frozen baseline for the GH1000 ALNS experiment."""

from functools import cache
from importlib import import_module
from pathlib import Path

from algo_rsi.experiment.records import digest

from . import gh_b, scope
from .scope import check

ROOT = Path(__file__).resolve().parents[2] / "examples/gh1000-c"
SPEC = gh_b.SPEC | {"kind": "alns", "holdoutReusedFrom": "B"}
PROJECT_SHA = "4e52f976301c7b645b24c74b463d2e0f2d02e772b64d518b3e9c088eee75cb92"
DEVELOPMENT_TREE_SHA = (
    "16b793f4711a71a5b41a85cbeb1c914ef9db4119e6a74c160afa28ae07c29941"
)
MAX_CALLS = 2_000
MAX_ITERATIONS = 600
BASELINE_SOURCE = "alnsOriginal5s"


@cache
def _reference():
    files = {
        path.name: path.read_bytes().decode()
        for path in ROOT.iterdir()
        if path.name != "test.json" and path.suffix.lower() in scope.EXTENSIONS
    }
    check(digest(files) == DEVELOPMENT_TREE_SHA, "GH1000 实验 C 的登记项目摘要不符")
    return files, scope.manifest(files)


def matches(files, cfg, *, development_only=False):
    if "original_policy.py" not in files:
        return False
    return gh_b._matches(
        files, cfg, development_only=development_only, reference=_reference
    )


def original(files, cfg):
    return matches(files, cfg) and digest(files) == PROJECT_SHA


@cache
def _judge():
    _reference()
    return import_module("examples.gh1000-c.judge")


def check_environment():
    from . import gh_alns

    gh_alns.check_environment()


def validate(source):
    from . import gh_alns

    gh_alns.validate(source)


def _run(case, source, deadline=None):
    from . import gh_alns

    return gh_b._run(case, source, deadline, runner=gh_alns.solve, judge=_judge())


def _measure(cases, source, base=None, *, phase, deadline=None):
    return gh_b._measure(
        cases, source, base, phase=phase, deadline=deadline, run=_run, judge=_judge()
    )


def _replay(cases, saved, base=None, *, phase):
    return gh_b._replay(cases, saved, base, phase=phase, judge=_judge())


def baseline(files, cfg):
    check(original(files, cfg), "GH1000 实验 C 需从登记的 ALNS 原版开始")
    return _measure(gh_b._cases(files, cfg), None, phase="full") | {
        "baselineSource": BASELINE_SOURCE
    }


def _replay_baseline(cases, saved):
    check(
        isinstance(saved, dict) and saved.get("baselineSource") == BASELINE_SOURCE,
        "ALNS 原版基线回执缺失",
    )
    evidence = {key: value for key, value in saved.items() if key != "baselineSource"}
    result = _replay(cases, evidence, phase="full")
    check(result["valid"] and result["score"] == 0, "ALNS 原版基线无效")
    return result | {"baselineSource": BASELINE_SOURCE}


def measure(files, cfg, *, baseline, deadline=None):
    check(
        matches(files, cfg, development_only=True),
        "GH1000 实验 C 与登记的开发项目不符",
    )
    cases = gh_b._cases(files, cfg)
    base = _replay_baseline(cases, baseline)
    return _measure(cases, files["policy.py"], base, phase="full", deadline=deadline)


def replay(files, cfg, saved, *, baseline=None):
    check(matches(files, cfg), "GH1000 实验 C 与登记项目不符")
    cases = gh_b._cases(files, cfg)
    if baseline is None:
        check(original(files, cfg), "GH1000 实验 C 需从登记的 ALNS 原版开始")
        return _replay_baseline(cases, saved)
    return _replay(cases, saved, baseline, phase="full")


def assess(files, cfg, winner, saved=None):
    check(original(files, cfg) and matches(winner, cfg), "GH1000 实验 C 与登记项目不符")
    return gh_b._assess(
        gh_b._cases(files, cfg, test=True),
        winner["policy.py"],
        saved,
        measure=_measure,
        replay=_replay,
    )


def proposal_context(baseline, *, total_distance=False):
    return {
        "signatures": [
            "parameters(customers, mean_window) -> (nearest, removal_min, removal_max, local_passes)",
            "construct(extra, delay, slack) -> number",
            "destroy(space, window, demand) -> number",
            "repair(extra, regret, single, use_regret, slack) -> number",
            "local_search(move, before, after, progress) -> bool",
            "acceptance(loss, threshold, progress, stale) -> bool",
            "selection(weight, reward, progress) -> number",
        ],
        "semantics": {
            "construct": "Lower priority wins among feasible insertions.",
            "destroy": "Lower priority means more related. Inputs are normalized.",
            "repair": "Lower priority wins. single means no alternative insertion.",
            "local_search": "Moves: 0 relocate, 1 swap, 2 2-opt. Host checks feasibility.",
            "acceptance": "threshold is the Metropolis allowance. progress is a 0–1 fraction.",
            "selection": "Return the updated operator weight. Reward is 0, 1, 4 or 8.",
            "units": "Time and distance use integer tenths unless normalized.",
        },
        "bounds": {
            "nearest": [1, 150],
            "removal_min": [1, 200],
            "removal_max": [1, 200],
            "local_passes": [0, 5],
        },
        "searchGuards": {
            "vehicles": {
                "direction": "min",
                "perInstance": [
                    row["vehicles"] for row in baseline["artifacts"]["instances"]
                ],
            }
        },
        "protocol": (
            "ALNS, 5 seconds per case including initialization, fixed starting seed. "
            "Each policy block is one return expression. parameters returns an integer tuple, "
            "or a conditional choosing such tuples. Other blocks use named arguments, numeric "
            "literals, arithmetic, comparisons, Boolean logic, conditional expressions "
            "or min/max/abs. Keep removal_min <= removal_max. Numeric outputs must be finite. "
            "Return a Boolean for local_search and acceptance. "
            + (
                "Minimize the sum of the six case distances. Mean relative distance improvement is auxiliary."
                if total_distance
                else "Fitness is the mean relative distance improvement in percent,"
            )
            + (
                " Each case must use at most its baseline vehicles."
                if total_distance
                else " with at most the baseline vehicles per case."
            )
        ),
    }
