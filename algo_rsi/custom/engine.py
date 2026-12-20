"""Budgeted OpenEvolve search on a frozen custom evaluator and development set."""

import asyncio
import hashlib
import json
import math
import tempfile
from collections.abc import Callable
from copy import deepcopy
from functools import partial
from pathlib import Path
from time import monotonic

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

from algo_rsi.agent import CodexAgent, routing, settings
from algo_rsi.agent.provider import matches_model
from algo_rsi.engine import BLOCKING_ERRORS
from algo_rsi.limits import MAX_ATTEMPTS, MAX_SEARCH_CALLS, MAX_SOURCE_BYTES

from . import runtime, worker
from .islands import Search
from .strategy import stop_reason, validate
from .worker import build_prompt, compare, decode_proposal

CODEX_MODEL = routing.LEGACY_MODEL
SEARCH_POLICY = "search"
ATTEMPTS_POLICY = "attempts"
LEGACY_MAX_ATTEMPTS = 4

__all__ = [
    "CODEX_MODEL",
    "build_prompt",
    "compare",
    "decode_proposal",
    "evolve",
    "feedback_for",
]


def feedback_for(event: dict, parent_score: float) -> dict:
    evaluation = event["evaluation"]
    row = {
        "id": event["id"],
        "verdict": event["verdict"],
        "parent_score": parent_score,
        "score": evaluation["score"] if evaluation else None,
    }
    if response := event["receipt"]["response"]:
        row["hypothesis"] = response["hypothesis"]
    return row


def complete(policy, limit, attempts, valid):
    return valid > 0 and (attempts == limit or (policy is None and valid >= 2))


def _controller(
    folder: Path,
    algorithm: str,
    policy: str | None,
    search: Search | None,
    model_policy: dict,
) -> ProcessParallelController:
    # The source is encoded as JSON inside the CLI's JSON event stream.
    options = {"output_limit": 768 * 1024} if policy else {}
    agent = {
        name: settings.client(
            routing.provider_of(model_policy),
            name,
            codex=lambda m: CodexAgent(model=m, timeout=90, **options),
        )
        for name in model_policy["weights"]
    }
    length = MAX_SOURCE_BYTES if policy else runtime.LEGACY_SOURCE_BYTES
    return controller_for(
        folder, algorithm, search, worker.Client, worker.__file__, agent, length
    )


def controller_for(
    folder,
    algorithm,
    search,
    client,
    evaluator,
    agent,
    length,
    *,
    cascade=False,
    transport=None,
):
    """A persistent OpenEvolve population with a frozen native pool width."""
    if transport is None:
        (folder / "full_rewrite_user.txt").write_text("{current_program}")
    model = LLMModelConfig(
        name="codex", init_client=partial(client, folder=folder, agent=agent)
    )
    config = Config(
        language="python",
        diff_based_evolution=False,
        max_code_length=length,
        prompt=transport or PromptConfig(template_dir=str(folder)),
        llm=LLMConfig(models=[model], retries=0),
        evaluator=EvaluatorConfig(
            parallel_evaluations=getattr(search, "workers", 1),
            max_retries=0,
            cascade_evaluation=cascade,
            cascade_thresholds=[0.5, 0.5],
            evaluator_args={"directory": str(folder)},
        ),
        database=search.config
        if search
        else DatabaseConfig(
            num_islands=1,
            feature_bins=1,
            archive_size=1,
            exploration_ratio=0,
            exploitation_ratio=1,
        ),
    )
    if search:
        return ProcessParallelController(
            config,
            evaluator,
            search,
            island_selector=search.island_selector
            if getattr(search, "continuous", False)
            else lambda ctx: search.island_for(ctx.iteration),
        )
    db = ProgramDatabase(config.database)
    db.add(Program(id="P00", code=algorithm, metrics={"combined_score": 1}))
    return ProcessParallelController(config, evaluator, db)


def evolve(
    *,
    description: str,
    goal: str,
    direction: str,
    algorithm: str,
    evaluator: str,
    cases: list,
    baseline: dict,
    limit: int,
    emit: Callable,
    stop: Callable,
    policy: str | None = None,
    strategy: dict | None = None,
    on_stop: Callable[[str, float], None] | None = None,
    model_policy: dict | None = None,
    read_only: dict | None = None,
) -> str:
    """Select the best source within the confirmed attempt budget."""
    max_attempts = MAX_ATTEMPTS if policy else LEGACY_MAX_ATTEMPTS
    if policy == SEARCH_POLICY:
        validate(strategy)
        max_attempts = MAX_SEARCH_CALLS
    elif strategy is not None:
        raise ValueError("invalid_plan")
    if (
        policy not in (None, ATTEMPTS_POLICY, SEARCH_POLICY)
        or type(limit) is not int
        or not 1 <= limit <= max_attempts
        or direction not in ("min", "max")
        or not isinstance(baseline, dict)
        or baseline.get("valid") is not True
        or type(baseline.get("score")) not in (int, float)
        or not math.isfinite(baseline["score"])
        or not cases
        or not description.strip()
        or not goal.strip()
    ):
        raise ValueError("invalid_plan")
    source_limit = MAX_SOURCE_BYTES if policy else runtime.LEGACY_SOURCE_BYTES
    runtime.validate_source(algorithm, "algorithm", source_limit=source_limit)
    runtime.validate_source(evaluator, "evaluator", source_limit=source_limit)
    if model_policy is None:
        model_policy = routing.snapshot()
    routing.validate(model_policy)
    started = monotonic()
    search = (
        Search(strategy, algorithm, baseline["score"], direction) if strategy else None
    )
    with tempfile.TemporaryDirectory(prefix="rsi-custom-") as tmp:
        folder = Path(tmp)
        worker_inputs = {"cases": cases, "evaluator": evaluator}
        proof = baseline.get("artifacts", {}).get("feasibility", {})
        if search is not None and proof.get("version") == 1:
            worker_inputs["checkMode"] = proof["mode"]
        worker.write(folder / "inputs.json", worker_inputs)
        controller = _controller(folder, algorithm, policy, search, model_policy)
        controller.start()
        try:
            return asyncio.run(
                _run(
                    controller,
                    folder,
                    description,
                    goal,
                    direction,
                    baseline["score"],
                    limit,
                    emit,
                    stop,
                    policy,
                    strategy,
                    started,
                    on_stop,
                    model_policy,
                    read_only,
                )
            )
        finally:
            controller.stop()


async def _run(
    controller,
    folder,
    description,
    goal,
    direction,
    score,
    limit,
    emit,
    stop,
    policy,
    strategy,
    started,
    on_stop,
    model_policy,
    read_only,
):
    search = controller.database if strategy else None
    best, stale = "P00", 0

    def reason(attempts: int, elapsed: float) -> str | None:
        return stop_reason(
            strategy,
            limit=limit,
            attempts=attempts,
            valid=valid,
            stale=stale,
            best=score,
            direction=direction,
            elapsed=elapsed,
        )

    elite = controller.database.get_best_program()
    seen, feedback, valid = [worker.source_key(elite.code)], [], 0
    for i in range(1, limit + 1):
        if search:
            elapsed = monotonic() - started
            ending = reason(i - 1, elapsed)
            if ending or stop():
                ending = ending or "manual"
                break
            parent, island = search.select(i)
            current = search.parent
            parent_score = current.metrics["combined_score"] * (
                1 if direction == "max" else -1
            )
            feedback = feedback[-8:]
        else:
            if stop():
                break
            parent, current, parent_score = best, elite, score
        key = f"P{i:02d}"
        path = folder / key
        path.mkdir()
        prompt = build_prompt(
            description=description,
            goal=goal,
            direction=direction,
            source=current.code,
            parent=parent,
            parent_score=parent_score,
            id=key,
            remaining=limit + 1 - i,
            feedback=feedback,
            policy=policy,
            read_only=read_only,
        )
        requested = routing.pick(model_policy, i)
        grant = {
            "requestedModel": requested,
            "id": key,
            "source": current.code,
            "parent_score": parent_score,
            "direction": direction,
            "prompt": prompt,
            "rank": current.metrics["combined_score"],
            "seen": seen,
            "policy": policy,
        }
        start = {
            "id": key,
            "phase": "started",
            "parent": parent,
            "requestedModel": requested,
        }
        if search:
            lineage = search.lineage()
            start.update(island=island, **lineage)
        if emit(start) is False:
            ending = "manual"
            elapsed = monotonic() - started
            break
        (folder / "grant.json").write_text(json.dumps(grant, allow_nan=False))
        event = {
            "id": key,
            "phase": "finished",
            "requestedModel": requested,
            "parent": parent,
            "source": None,
            "evaluation": None,
            "best": best,
            "verdict": "engine_error",
            "feedback": feedback.copy(),
            "receipt": None,
        }
        try:
            selected = await asyncio.wait_for(
                controller.run_evolution(start_iteration=i, max_iterations=1),
                timeout=150,
            )
            receipt = event["receipt"] = json.loads((path / "receipt.json").read_text())
            if (
                receipt["prompt"] != prompt
                or receipt["prompt_sha256"]
                != hashlib.sha256(prompt.encode()).hexdigest()
            ):
                raise ValueError("prompt_mismatch")
            if not matches_model(
                receipt,
                requested,
                strict=True,
                provider=routing.provider_of(model_policy),
            ):
                raise ValueError("model_mismatch")
            verdict = receipt["status"]
            if verdict == "ok":
                response = decode_proposal(
                    receipt["response_text"], seen_keys=seen, policy=policy
                )
                if response != receipt["response"]:
                    raise ValueError("response_mismatch")
                source = event["source"] = response["source"]
                seen.append(worker.source_key(source))
                result = event["evaluation"] = json.loads(
                    (path / "evaluation.json").read_text()
                )
                if result and result["valid"]:
                    valid += 1
                    verdict = {1: "promoted", 0: "tie", -1: "rejected"}[
                        compare(result, score, direction)
                    ]
                else:
                    verdict = "invalid_candidate"
            expected = event["source"] if verdict == "promoted" else elite.code
            if selected.code != expected:
                raise ValueError("unexpected_elite")
            if search and sum(search.island_generations) != valid:
                raise ValueError("population_mismatch")
            elite = selected
        except Exception:
            emit(event)
            raise
        event["verdict"] = verdict
        feedback.append(feedback_for(event, parent_score))
        if verdict == "promoted":
            best = event["best"] = key
            score = event["evaluation"]["score"]
        if search:
            if verdict == "promoted":
                stale = 0
            elif verdict in ("rejected", "tie"):
                stale += 1
            actual_best, elites = search.selection()
            if actual_best != best or elites[0] != best:
                raise ValueError("unexpected_archive")
            elapsed = monotonic() - started
            event.update(elapsed=elapsed, island=island, elites=elites, **lineage)
        emit(deepcopy(event))
        if search:
            ending = verdict if verdict in BLOCKING_ERRORS else reason(i, elapsed)
            if ending:
                break
        elif complete(policy, limit, i, valid) or verdict in BLOCKING_ERRORS:
            break
    if search and on_stop:
        on_stop(ending, elapsed)
    return elite.code
