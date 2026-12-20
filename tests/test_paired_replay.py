import json

import pytest

from algo_rsi.projects import gh_e, stability


def test_pairing_persists_before_run_and_replays_without_search(tmp_path, monkeypatch):
    key = "a" * 32
    root = tmp_path / "stability" / key
    record = {
        "id": key,
        "study": gh_e.SPEC,
        "snapshot": "initial",
        "frozen": "P07",
        "status": "completed",
    }
    sources = {"P00": {"version": 0}, "P07": {"version": 7}}
    cases = {
        k: [{"name": f"{k}-{i}", "index": i} for i in range(6)]
        for k in ("development", "holdout")
    }
    monkeypatch.setattr(stability, "_inputs", lambda _: (record, sources, cases))
    runner = stability.gh_e_runner
    monkeypatch.setattr(runner, "check_environment", lambda: None)
    calls = []

    def solve(case, source, *, vehicle_cap, seed):
        assert json.loads((root / "plan.json").read_bytes())["seeds"] == [7, 8]
        cap = seed + case["index"]
        changed = source["version"] != 0
        assert vehicle_cap == (cap if changed else None)
        if changed:
            assert (root / f"{case['name'].split('-')[0]}-{seed}-P00.json").exists()
        calls.append((seed, case["name"], changed))
        return {
            "name": case["name"],
            "valid": True,
            "observation": {"seed": seed},
            "evidence": {"seed": seed},
            "vehicles": cap + int(changed and seed == 8 and case["index"] == 0),
            "distance": 90 if changed else 100,
        }

    def replay(case, row, *, vehicle_cap, seed):
        assert row["name"] == case["name"]
        assert row["evidence"]["seed"] == seed
        assert vehicle_cap in (None, seed + case["index"])

    monkeypatch.setattr(runner, "solve", solve)
    monkeypatch.setattr(runner, "replay_row", replay)
    with pytest.raises(ValueError):
        stability.run(tmp_path, key, [7, 7])
    stability.run(tmp_path, key, [7, 8])
    assert len(calls) == len(set(calls)) == 48
    assert stability.view(tmp_path, record) is None
    with pytest.raises(FileExistsError):
        stability.run(tmp_path, key, [9])
    report = stability.verify(tmp_path, key)
    assert stability.verify(tmp_path, key) == stability.view(tmp_path, record) == report
    for dataset in cases:
        assert report[dataset]["wins"] == report[dataset]["invalid"] == 1
        assert report[dataset]["mean"] == 10
        assert report[dataset]["passed"] == 11
    assert len(calls) == 48
    assert stability.view(tmp_path, record | {"snapshot": "changed"}) is None
    path = root / "development-7-P07.json"
    path.write_bytes(path.read_bytes().replace(b'"distance":90', b'"distance":10'))
    with pytest.raises(ValueError, match="配对批次"):
        stability.verify(tmp_path, key)
    (root / "verified.json").write_text("{}")
    assert stability.view(tmp_path, record) is None


def test_no_baseline_does_not_remove_vehicle_constraint(monkeypatch):
    monkeypatch.setattr(stability.gh_e_runner, "solve", lambda *_: pytest.fail())
    rows = stability._batch([{"name": "one"}], {}, 7, [{"valid": False}])
    assert not rows[0]["valid"]
    with pytest.raises(ValueError, match="缺少求解证据"):
        stability._verify([{"name": "one"}], [rows[0] | {"valid": True}], 7, None)


def test_unavailable_sandbox_stops_batches_and_cannot_publish(tmp_path, monkeypatch):
    key = "b" * 32
    config = {"solverSeconds": 2}
    record = {
        "id": key,
        "snapshot": "snap",
        "frozen": "P25",
        "config": config,
        "study": gh_e.spec(config),
    }
    cases = {"development": [{"name": "first"}], "holdout": [{"name": "never"}]}
    monkeypatch.setattr(
        stability, "_inputs", lambda _: (record, {"P00": {}, "P25": {}}, cases)
    )
    calls = []

    def unavailable(case, *args, **kwargs):
        assert kwargs["seconds"] == 2
        calls.append(case["name"])
        raise stability.RunnerUnavailable("unavailable")

    monkeypatch.setattr(stability.gh_e_runner, "check_environment", lambda: None)
    monkeypatch.setattr(stability.gh_e_runner, "solve", unavailable)
    with pytest.raises(stability.RunnerUnavailable):
        stability.run(tmp_path, key, [101, 202])
    root = tmp_path / "stability" / key
    assert calls == ["first"]
    assert (
        json.loads((root / "blocked.json").read_bytes())["batch"]
        == "development-101-P00.json"
    )
    assert not (root / "manifest.json").exists()
