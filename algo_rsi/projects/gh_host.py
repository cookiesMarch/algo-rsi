"""Run the study's isolated solver with a fixed wall clock after instance read."""

from importlib import import_module
from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic, perf_counter_ns

from . import runner
from .scope import check

# The fixed, shipped judge is shared with the downloadable project. The study
# never imports solver code or a judge from an experiment or a user snapshot.
_JUDGE = import_module("examples.gh400-study.judge")
verify = _JUDGE.verify


def solve(kind, source, raw, seconds):
    """Include staging, sandbox startup and algorithm preprocessing in the budget."""
    check(kind == "greedy", "未知 GH400 求解器")
    _JUDGE._limit(seconds)
    payload = _JUDGE._data(raw)
    payload["seconds"] = seconds
    start = perf_counter_ns()
    deadline = monotonic() + seconds
    with TemporaryDirectory(dir="/private/tmp") as temp:
        path = Path(temp) / "solver"
        runner._stage(path, {"solver.py": source})
        routes = runner._execute(
            path, "solver.py:solve", payload, deadline, seed=payload["seed"]
        )
        stamp = perf_counter_ns() - start
    return {
        "routes": routes,
        "elapsed_ns": stamp,
        "runtime_ns": perf_counter_ns() - start,
    }
