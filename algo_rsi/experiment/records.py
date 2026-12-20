"""The approval digest binds every user-visible input, including the project tree."""

import fcntl
import json
import os
import tempfile
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from hashlib import sha256
from pathlib import Path

from algo_rsi.engine import check_attempt_limit
from algo_rsi.problems import DEFAULT, resolve
from algo_rsi.rules import render_rule


def encode(data: object) -> bytes:
    return json.dumps(
        data, sort_keys=True, ensure_ascii=False, allow_nan=False, separators=(",", ":")
    ).encode()


def digest(data: object) -> str:
    return sha256(encode(data)).hexdigest()


def definition(
    source: dict,
    goal: str,
    mode: str,
    limit: int,
    check_depot: bool,
    *,
    scenario: str = DEFAULT,
    description: str = "",
    dataset: list[dict] | None = None,
    policy: str | None = None,
) -> dict:
    check_attempt_limit(limit, policy)
    if (
        mode not in ("fixture", "codex")
        or (policy is not None and mode != "codex")
        or not isinstance(goal, str)
        or type(check_depot) is not bool
        or not isinstance(description, str)
        or len(description) > 1000
        or (description and not description.strip())
        or any(ord(c) < 32 and c not in "\t\n\r" for c in description)
    ):
        raise ValueError("invalid_plan")
    problem = resolve(scenario)
    if dataset is not None:
        dataset = problem.upload.validate_dataset(dataset)
        plan = problem.upload.plan(goal, check_depot=check_depot, dataset=dataset)
        if plan["budget"]["development"] != len(dataset) or plan[
            "developmentSeeds"
        ] != list(problem.adapter.DEV_SEEDS[: len(dataset)]):
            raise ValueError("incompatible_dataset")
        plan.update(dataSource="upload", holdoutSource="synthetic")
    else:
        plan = problem.adapter.plan(goal, check_depot=check_depot)
    fields = {
        "schemaVersion": 1,
        "project": source,
        "plan": plan,
        "mode": mode,
        "limit": limit,
        "timeoutSeconds": 90,
        "requestedModel": "gpt-6.2-sol" if mode == "codex" else None,
    }
    if fields["plan"]["scenario"] != scenario:
        raise ValueError("incompatible_adapter")
    if dataset is not None:
        fields.update(dataset=dataset, datasetSha256=digest(dataset))
    if description:
        fields["description"] = description
    if policy is not None:
        fields["policy"] = policy
    return dict(fields, token=digest(fields))


def prepare(
    root: Path,
    goal: str,
    *,
    scenario: str = DEFAULT,
    description: str = "",
    dataset: list[dict] | None = None,
    mode: str = "fixture",
    limit: int = 4,
    check_depot: bool = True,
    policy: str | None = None,
) -> dict:
    if mode == "codex":
        from algo_rsi.agent import settings

        if settings.current().provider != "codex":
            raise ValueError("旧版固定 Codex 演示不支持 Qoder，请从项目工作台创建实验")
    problem = resolve(scenario)
    source = problem.adapter.project(root)
    problem.check_source(source["files"])
    if source["target"]["source"] != render_rule(
        problem.adapter.BASELINE_RULE, scenario=scenario
    ):
        raise ValueError("source_drift")
    return definition(
        source,
        goal,
        mode,
        limit,
        check_depot,
        scenario=scenario,
        description=description,
        dataset=dataset,
        policy=policy,
    )


def now() -> str:
    return datetime.now(UTC).isoformat()


def save(path: Path, data: object) -> None:
    # Bounded journal. Never expose a partial JSON line.
    raw = data if isinstance(data, bytes) else encode(data)
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as temp:
        temp.write(raw)
        temp.flush()
        os.fsync(temp.fileno())
    os.replace(temp.name, path)
    directory = os.open(path.parent, os.O_RDONLY)
    try:
        os.fsync(directory)
    finally:
        os.close(directory)


@contextmanager
def lock(path: Path, *, wait: bool = True) -> Iterator[None]:
    with path.open("rb") as handle:
        fcntl.flock(handle, fcntl.LOCK_EX | (0 if wait else fcntl.LOCK_NB))
        yield


def load(path: Path) -> dict | None:
    try:
        return json.loads(path.read_bytes())
    except FileNotFoundError:
        return None


def events(folder: Path) -> list[dict]:
    return [
        json.loads(line) for line in (folder / "events.jsonl").read_bytes().splitlines()
    ]


def snapshot(folder: Path) -> dict:
    experiment = json.loads((folder / "experiment.json").read_bytes())
    decision = load(folder / "decision.json")
    frozen = load(folder / "freeze.json")
    log = events(folder)
    baseline = load(folder / "baseline.json")
    base = experiment["project"]["sha"]
    best = next((e["best"] for e in reversed(log) if "best" in e), base)
    if decision:
        status = decision["status"]
    else:
        try:
            with lock(folder / "writer", wait=False):
                # A terminal write may have raced the initial read above.
                if (folder / "decision.json").exists():
                    return snapshot(folder)
                status = "interrupted"
        except BlockingIOError:
            status = "frozen" if frozen else "running" if baseline else "preparing"
    return {
        "experiment": experiment,
        "status": status,
        "baseline": baseline,
        "best": best,
        "attempts": sum(e["phase"] == "started" for e in log),
        "events": log,
        "decision": decision,
        "freeze": frozen,
        "review": load(folder / "review.json"),
    }
