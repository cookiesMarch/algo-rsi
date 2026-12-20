"""One single-use run directory, one budget. No retry on interrupted writes."""

import secrets
from pathlib import Path
from uuid import uuid4

from algo_rsi.agent import CodexAgent, build_prompt
from algo_rsi.delivery import Trials
from algo_rsi.engine import BLOCKING_ERRORS, search
from algo_rsi.problems import resolve
from tools.engine_check import FixedAgent

from .decision import freeze
from .records import digest, encode, lock, now, prepare, save, snapshot


def _control(folder: Path, message: str | None) -> None:
    with lock(folder / "control"):
        state = snapshot(folder)
        if (
            state["status"] not in ("preparing", "running")
            or (folder / "stop").exists()
        ):
            raise ValueError("not_running")
        if message is None:
            save(folder / "stop", now())
            return
        exp = state["experiment"]
        if state["attempts"] >= exp["limit"]:
            raise ValueError("exhausted")
        base = exp["project"]["sha"]
        problem = resolve(exp["plan"]["scenario"])
        build_prompt(
            scenario=problem.id,
            parent=base,
            incumbent=base,
            parent_rule=problem.adapter.BASELINE_RULE,
            remaining=1,
            feedback=[],
            suggestion=message,
        )
        save(folder / "suggestion", message.encode())


def stop(folder: Path) -> None:
    _control(folder, None)


def suggest(folder: Path, text: str) -> None:
    if not isinstance(text, str) or not text.strip():
        raise ValueError("invalid_suggestion")
    _control(folder, text)


class _Stopped(Exception):
    pass


class Journal:
    def __init__(self, folder: Path, experiment: dict):
        self.folder, self.experiment = folder, experiment
        self.adapter = resolve(experiment["plan"]["scenario"]).adapter
        self.base = experiment["project"]["sha"]
        self.scores = {}
        self.events = []

    def stopped(self) -> bool:
        return (self.folder / "stop").exists()

    def suggestion(self) -> str:
        with lock(self.folder / "control"):
            path = self.folder / "suggestion"
            if not path.exists():
                return ""
            text = path.read_text()
            path.unlink()
            return text

    def emit(self, event: dict) -> None:
        with lock(self.folder / "control"):
            if event["phase"] == "started":
                if self.stopped():
                    raise _Stopped
                if len(self.events) >= 2 * self.experiment["limit"]:
                    raise ValueError("exhausted")
            else:
                event.update(
                    firstChange=None,
                    feedbackOut={"id": event["id"], "error": event["verdict"]},
                )
                if trial := event["trial"]:
                    parent, child = self.scores[event["parent"]], trial["evaluation"]
                    self.scores[trial["sha"]] = child
                    rule = event["receipt"]["response"]["rule"]
                    event.update(
                        firstChange=self.adapter.first_change(parent, child),
                        feedbackOut=self.adapter.feedback_for(
                            event["id"], rule, parent, child
                        ),
                    )
                    location = self.folder / "candidates" / event["id"]
                    location.mkdir(parents=True)
                    for key in ("patch", "diff"):
                        save(location / key, trial[key].encode())
            self.events.append(
                dict(
                    event,
                    runId=self.experiment["runId"],
                    seq=len(self.events) + 1,
                    at=now(),
                )
            )
            save(
                self.folder / "events.jsonl",
                b"".join(encode(e) + b"\n" for e in self.events),
            )

    def finish(self, status: str, reason: str, **extra) -> None:
        decision = {
            "status": status,
            "reason": reason,
            "eligible": status == "eligible",
            "base": self.base,
            "frozen": None,
            "patch": None,
            "patchSha256": None,
            "holdout": None,
            "completedAt": now(),
            "experimentDigest": digest(self.experiment),
            "eventsDigest": digest(self.events),
            "baselineDigest": digest(self.scores.get(self.base)),
        }
        decision.update(extra)
        save(self.folder / "decision.sha256", digest(decision).encode())
        save(self.folder / "decision.json", decision)


def run(root: Path, folder: Path, draft: dict, *, confirm: str) -> dict:
    try:
        expected = prepare(
            root,
            draft["plan"]["goal"],
            scenario=draft["plan"]["scenario"],
            description=draft.get("description", ""),
            dataset=draft.get("dataset"),
            mode=draft["mode"],
            limit=draft["limit"],
            policy=draft.get("policy"),
        )
    except (KeyError, TypeError) as exc:
        raise ValueError("invalid_plan") from exc
    if (
        not expected["plan"]["valid"]
        or confirm != expected["token"]
        or digest(draft) != digest(expected)
    ):
        raise ValueError("confirmation_required")
    if folder.resolve().is_relative_to(root.resolve()):
        raise ValueError("external_folder_required")
    trials = Trials(
        root,
        expected["project"]["sha"],
        scenario=expected["plan"]["scenario"],
        dataset=expected.get("dataset"),
    )
    adapter = trials.problem.adapter
    trials.check()
    folder.mkdir(mode=0o700, parents=True, exist_ok=False)
    fixture = expected["mode"] == "fixture"
    count = expected["plan"]["budget"]["holdout"]
    seeds = (
        list(range(1, count + 1))
        if fixture
        else secrets.SystemRandom().sample(range(2**32), count)
    )
    while set(seeds).intersection(adapter.DEV_SEEDS):
        seeds = secrets.SystemRandom().sample(range(2**32), count)
    exp = dict(
        expected, runId=uuid4().hex, createdAt=now(), holdoutCommitment=digest(seeds)
    )
    save(folder / "events.jsonl", b"")
    save(folder / "control", b"")
    save(folder / "writer", b"")
    journal = Journal(folder, exp)
    with lock(folder / "writer"):
        save(folder / "experiment.json", exp)
        try:
            agent = (
                FixedAgent(limit=exp["limit"])
                if fixture
                else CodexAgent(model=exp["requestedModel"])
            )
            baseline = trials.evaluate(
                trials.base, adapter.BASELINE_RULE, trials.development_seeds
            )
            journal.scores[trials.base] = baseline
            save(folder / "baseline.json", baseline)
            best = search(
                trials=trials,
                agent=agent,
                baseline=baseline,
                emit=journal.emit,
                limit=exp["limit"],
                policy=exp.get("policy"),
                suggestion=journal.suggestion,
                stop=journal.stopped,
            )
            with lock(folder / "control"):
                if journal.stopped():
                    raise _Stopped
                if journal.events and journal.events[-1]["verdict"] in BLOCKING_ERRORS:
                    journal.finish("blocked", journal.events[-1]["verdict"])
                    return snapshot(folder)
                if len(journal.scores) < 3:
                    journal.finish("rejected", "insufficient_trials")
                    return snapshot(folder)
                if (
                    best == trials.base
                    or adapter.compare(journal.scores[best], baseline) >= 0
                ):
                    journal.finish("rejected", "no_winner")
                    return snapshot(folder)
                winner = next(
                    e
                    for e in journal.events
                    if e.get("trial") and e["trial"]["sha"] == best
                )
                frozen = freeze(trials.base, winner, now())
                save(folder / "freeze.json", frozen)
            trial = winner["trial"]
            save(folder / "final.patch", trial["patch"].encode())
            before = trials.evaluate(trials.base, adapter.BASELINE_RULE, seeds)
            after = trials.evaluate(best, winner["receipt"]["response"]["rule"], seeds)
            journal.finish(
                **adapter.assess(before, after, seeds, trial["regression"]),
                frozen=best,
                patch=trial["patch"],
                patchSha256=frozen["patchSha256"],
            )
        except _Stopped:
            journal.finish("stopped", "user_stop")
        except Exception:
            journal.finish("blocked", "execution_failed")
            raise
        return snapshot(folder)
