"""Replay elapsed-time evidence without launching a solver or a proposal."""

import json
import shutil
from pathlib import Path

import pytest

from algo_rsi.projects import history, search, timed
from examples.projects.gh400 import judge

RUN = "63f752bca03c453db3e0aac6a1aa9a8a"


@pytest.fixture(autouse=True)
def no_search(monkeypatch):
    def unexpected(*args, **kwargs):
        pytest.fail("Timed replay must not solve a new search")

    monkeypatch.setattr(timed, "_run", unexpected)


def test_timed_replay_rechecks_every_measured_version(monkeypatch):
    replay = timed.replay
    scores = []

    def capture(files, result):
        actual = replay(files, result)
        scores.append(actual["score"])
        return actual

    monkeypatch.setattr(timed, "replay", capture)
    assert search.verify(history.BUNDLED / RUN) == {"verified": True}
    assert scores == [10437.2, 11356.5, 10388.3]


@pytest.mark.parametrize(
    "case",
    [
        "baseline",
        "duplicate",
        "overdue",
        "distance",
        "seed",
        "budget",
        "runtime",
        "missing",
        "report",
        "adopted",
    ],
)
def test_replay_rejects_changed_evidence_even_when_record_rehashed(
    case, monkeypatch, tmp_path
):
    folder = tmp_path / RUN
    shutil.copytree(history.BUNDLED / RUN, folder)
    monkeypatch.setattr(history, "BUNDLED", tmp_path)
    record = history.load(folder)
    first, second = (row["evaluation"] for row in record["events"])
    artifacts = second["artifacts"]
    if case == "baseline":
        record["baseline"]["artifacts"]["routes"][0].pop()
    elif case == "duplicate":
        first["artifacts"]["routes"][0].append(1)
    elif case == "overdue":
        artifacts["elapsed_ns"] = 5_000_000_001
        artifacts["benchmark"]["elapsed"] = 5.000000001
    elif case == "distance":
        second["score"] = second["metrics"]["distance"] = 10366.7
    elif case == "seed":
        artifacts["benchmark"]["seed"] = 41
    elif case == "budget":
        artifacts["benchmark"]["seconds"] = 15
    elif case == "runtime":
        artifacts["benchmark"]["runtime_ns"] = 3_000_000_000
    elif case == "missing":
        del artifacts["benchmark"]
    elif case == "report":
        artifacts["feasibility"]["checks"] = []
    elif case == "adopted":
        record["selected"] = "P02"
    history.store(folder, record)
    with pytest.raises(ValueError):
        search.verify(folder)


def test_default_control_and_frozen_policy_repeat():
    folder = history.BUNDLED / RUN
    record = history.load(folder)
    files = history.snapshot(folder, record)
    data = json.loads(files["instance.json"])
    proof = Path(__file__).resolve().parents[1] / "evidence" / "gh400"
    observations = json.loads((proof / "original.json").read_bytes())["observations"]
    for seconds, expected in ((5, 10437.2), (15, 10366.7)):
        actual = judge.replay(data, observations[str(seconds)], seconds * timed.NS)
        assert actual["valid"] and actual["score"] == expected
        assert actual["metrics"]["customers"] == 400
    frozen = json.loads((proof / "frozen.json").read_bytes())
    version = history.select(folder, record, frozen["version"])
    assert frozen["id"] == RUN and frozen["version"] == record["best"]
    assert frozen["sha"] == version["sha"]
    assert (proof / "P02.py").read_text() == version["sources"]["policy.py"]
    assert (proof / "P02.diff").read_text() == version["diff"]
    repeat = json.loads((proof / "repeat.json").read_bytes())
    assert repeat["score"] == 10393.8 and timed.replay(files, repeat) == repeat
