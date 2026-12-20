"""Replay the exact evidence after detached commits become unavailable."""

import json
import shutil

import pytest
from test_delivery import git

from algo_rsi.experiment import prepare, run, verify
from vrptw.adapter import GOAL

pytest_plugins = ("test_delivery",)


def test_offline_after_new_head_and_missing_trials(repo):
    folder = repo.with_suffix(".evidence")
    draft = prepare(repo, GOAL)
    state = run(repo, folder, draft, confirm=draft["token"])
    clone = repo.parent / "portable"
    git(repo, "clone", "--quiet", "--no-local", str(repo), str(clone))
    git(clone, "config", "user.name", "Fixture")
    git(clone, "config", "user.email", "fixture@example.invalid")
    git(clone, "commit", "--allow-empty", "-qm", "new head")
    assert state["best"] not in git(clone, "rev-list", "--all")
    assert verify(clone, folder) == state
    copy = repo.parent / "bad"
    shutil.copytree(folder, copy)
    (copy / "final.patch").write_text("changed")
    with pytest.raises(ValueError):
        verify(clone, copy)
    events = (folder / "events.jsonl").read_text().replace("仅作工程测试。", "被篡改。")
    (folder / "events.jsonl").write_text(events)
    with pytest.raises(ValueError, match="events"):
        verify(clone, folder)


def test_review_requires_exact_confirmation_and_clean_locked_baseline(repo):
    from algo_rsi.experiment import review

    folder = repo.parent / "record"
    draft = prepare(repo, GOAL)
    state = run(repo, folder, draft, confirm=draft["token"])
    with pytest.raises(ValueError, match="confirmation_required"):
        review(repo, folder, confirm="")
    (repo / "dirty").write_text("pre-existing")
    with pytest.raises(ValueError, match="source_drift"):
        review(repo, folder, confirm=state["decision"]["patchSha256"])
    assert git(repo, "status", "--porcelain") == "?? dirty"


def test_cannot_relabel_a_changed_aggregate_as_a_valid_decision(repo):
    from hashlib import sha256

    folder = repo.with_suffix(".evidence")
    draft = prepare(repo, GOAL)
    state = run(repo, folder, draft, confirm=draft["token"])
    decision = state["decision"]
    decision["holdout"]["candidate"]["vehicles"] = 1
    altered = json.dumps(
        decision, sort_keys=True, ensure_ascii=False, separators=(",", ":")
    )
    (folder / "decision.json").write_text(altered)
    (folder / "decision.sha256").write_text(sha256(altered.encode()).hexdigest())
    with pytest.raises(ValueError, match="holdout"):
        verify(repo, folder)
