"""Grant one budgeted step at a time to a persistent OpenEvolve worker."""

import asyncio
import json
import tempfile
from collections.abc import Callable
from copy import deepcopy
from functools import partial
from pathlib import Path
from typing import Protocol

from openevolve.config import (
    Config,
    DatabaseConfig,
    EvaluatorConfig,
    LLMConfig,
    LLMModelConfig,
    PromptConfig,
)
from openevolve.database import Program, ProgramDatabase
from openevolve.process_parallel import ProcessParallelController

from algo_rsi.agent import build_prompt
from algo_rsi.agent.protocol import with_failure
from algo_rsi.delivery import Trials
from algo_rsi.limits import MAX_ATTEMPTS
from algo_rsi.rules import render_rule

from . import worker
from .feedback import check_development, feedback_for

__all__ = ["BLOCKING_ERRORS", "feedback_for", "search"]

BLOCKING_ERRORS = frozenset(
    {
        "quota",
        "auth",
        "unavailable",
        "cli_error",
        "invalid_events",
        "tool_use",
        "output_limit",
    }
)


def check_attempt_limit(limit: int, policy: str | None) -> None:
    maximum = MAX_ATTEMPTS if policy == "attempts" else 4
    if (
        policy not in (None, "attempts")
        or type(limit) is not int
        or not 1 <= limit <= maximum
    ):
        raise ValueError("invalid_plan")


class Agent(Protocol):
    def propose(self, *, seen: list, **request) -> dict: ...


def _controller(
    trials: Trials, folder: Path, agent: Agent
) -> ProcessParallelController:
    (folder / "full_rewrite_user.txt").write_text("{current_program}")
    model = LLMModelConfig(
        name="proposal", init_client=partial(worker.Client, folder=folder, agent=agent)
    )
    config = Config(
        language="python",
        diff_based_evolution=False,
        prompt=PromptConfig(template_dir=str(folder)),
        llm=LLMConfig(models=[model], retries=0),
        evaluator=EvaluatorConfig(
            parallel_evaluations=1,
            max_retries=0,
            cascade_evaluation=False,
            evaluator_args={"directory": str(folder)},
        ),
        database=DatabaseConfig(
            num_islands=1,
            feature_bins=1,
            archive_size=1,
            exploration_ratio=0,
            exploitation_ratio=1,
        ),
    )
    db = ProgramDatabase(config.database)
    db.add(
        Program(
            id=trials.base,
            code=render_rule(
                trials.problem.adapter.BASELINE_RULE, scenario=trials.problem.id
            ),
            metrics={"combined_score": 1},
        )
    )
    return ProcessParallelController(config, worker.__file__, db)


def search(
    *,
    trials: Trials,
    agent: Agent,
    baseline: dict,
    emit: Callable[[dict], None],
    limit: int = 4,
    policy: str | None = None,
    suggestion: Callable[[], str] = lambda: "",
    stop: Callable[[], bool] = lambda: False,
) -> str:
    """Return the selected commit after reaching the granted stop condition."""
    check_development(baseline, scenario=trials.problem.id, dataset=trials.dataset)
    check_attempt_limit(limit, policy)
    if not baseline["valid"]:
        raise ValueError("invalid_plan")
    with tempfile.TemporaryDirectory(prefix="rsi-engine-") as tmp:
        folder = Path(tmp)
        controller = _controller(trials, folder, agent)
        controller.start()
        try:
            return asyncio.run(
                _run(
                    controller,
                    folder,
                    trials,
                    baseline,
                    emit,
                    limit,
                    policy,
                    suggestion,
                    stop,
                )
            )
        finally:
            controller.stop()


async def _run(
    controller: ProcessParallelController,
    folder: Path,
    trials: Trials,
    baseline: dict,
    emit: Callable[[dict], None],
    limit: int,
    policy: str | None,
    suggestion: Callable[[], str],
    stop: Callable[[], bool],
) -> str:
    scenario = trials.problem.id
    adapter = trials.problem.adapter
    sha, rule, before = trials.base, adapter.BASELINE_RULE, baseline
    feedback, seen = [], [rule]
    for i in range(1, limit + 1):
        if stop():
            break
        trials.check()
        attempt_id = f"P{i:02d}"
        path = folder / attempt_id
        path.mkdir()
        request = {
            "parent": sha,
            "incumbent": sha,
            "remaining": limit + 1 - i,
            "feedback": feedback,
            "suggestion": suggestion(),
        }
        agent_request = dict(request, parent_rule=rule, scenario=scenario)
        build_prompt(**agent_request)
        grant = {
            "id": attempt_id,
            "root": str(trials.root),
            "base": trials.base,
            "request": agent_request,
            "seen": seen,
            "before": before,
            "dataset": trials.dataset,
            "rank": controller.database.get_best_program().metrics["combined_score"],
        }
        (folder / "grant.json").write_text(json.dumps(grant, allow_nan=False))
        event = dict(id=attempt_id, **request)
        emit(deepcopy(dict(event, phase="started")))
        receipt = trial = None
        failure = {"verdict": "engine_error"}
        try:
            best = await asyncio.wait_for(
                controller.run_evolution(start_iteration=i, max_iterations=1),
                timeout=420,
            )
            receipt = json.loads((path / "receipt.json").read_text())
            verdict = receipt["status"]
            if (path / "failure.json").exists():
                failure = json.loads((path / "failure.json").read_text())
                raise ValueError(failure["verdict"])
            if verdict == "ok":
                trial = json.loads((path / "trial.json").read_text())
                child = receipt["response"]["rule"]
                seen.append(child)
                delta = adapter.compare(trial["evaluation"], before)
                verdict = {-1: "promoted", 0: "tie", 1: "rejected"}[delta]
                feedback = [
                    feedback_for(
                        attempt_id,
                        child,
                        before,
                        trial["evaluation"],
                        scenario=scenario,
                        dataset=trials.dataset,
                    )
                ]
                promoted = best.code == trial["source"]
                if promoted != (delta < 0):
                    raise ValueError("unexpected_elite")
                if promoted:
                    sha, rule, before = trial["sha"], child, trial["evaluation"]
            else:
                feedback = with_failure(feedback, attempt_id, verdict)
            if best.code != render_rule(rule, scenario=scenario):
                raise ValueError("unexpected_elite")
        except Exception:
            emit(
                dict(
                    event,
                    phase="finished",
                    receipt=receipt,
                    trial=trial,
                    **failure,
                    best=request["parent"],
                )
            )
            raise
        emit(
            deepcopy(
                dict(
                    event,
                    phase="finished",
                    receipt=receipt,
                    trial=trial,
                    verdict=verdict,
                    best=sha,
                )
            )
        )
        if (policy is None and len(seen) == 3) or verdict in BLOCKING_ERRORS:
            break
    return sha
