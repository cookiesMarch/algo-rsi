from pathlib import Path

from algo_rsi.delivery import Trials
from algo_rsi.delivery.review import discard, retain

from .lifecycle import run, stop, suggest
from .records import digest, load, lock, now, prepare, save, snapshot
from .replay import verify


def review(root: Path, folder: Path, *, confirm: str) -> dict:
    with lock(folder / "control", wait=False):
        state = snapshot(folder)
        decision = state["decision"]
        if (
            not decision
            or not decision["eligible"]
            or not confirm
            or confirm != decision["patchSha256"]
        ):
            raise ValueError("confirmation_required")
        if (folder / "review.json").exists():
            raise ValueError("already_reviewed")
        trials = Trials(
            root, decision["base"], scenario=state["experiment"]["plan"]["scenario"]
        )
        trials.check()
        verified = verify(root, folder)
        if verified != state:
            raise ValueError("evidence_changed")
        winner = next(
            e
            for e in state["events"]
            if e.get("trial") and e["trial"]["sha"] == decision["frozen"]
        )
        result = retain(
            trials,
            state["experiment"]["runId"],
            winner["receipt"]["response"]["rule"],
            decision["patch"],
        )
        result.update(at=now(), patchSha256=confirm)
        result["digest"] = digest(result)
        save(folder / "review.json", result)
        return result


def withdraw(root: Path, folder: Path, *, confirm: str) -> dict:
    with lock(folder / "control", wait=False):
        review = load(folder / "review.json")
        if (
            not review
            or not confirm
            or confirm != review["sha"]
            or "withdrawnAt" in review
        ):
            raise ValueError("confirmation_required")
        state = verify(root, folder)
        discard(root, state["experiment"]["runId"], confirm)
        del review["digest"]
        review["withdrawnAt"] = now()
        review["digest"] = digest(review)
        save(folder / "review.json", review)
        return review


__all__ = [
    "prepare",
    "review",
    "run",
    "snapshot",
    "stop",
    "suggest",
    "verify",
    "withdraw",
]
