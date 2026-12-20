"""Migration acceptance only. Candidate regression must allow different routes."""

import hashlib
import json
import subprocess
import zipfile
from pathlib import Path


def test_strong_matches_archived_instances_routes_and_judgment(tmp_path):
    from vrptw.adapter import DEV_SEEDS, evaluate

    archive = Path(".scratch/final-demo/archive/vrptw-legacy.zip")
    assert hashlib.sha256(archive.read_bytes()).hexdigest() == (
        "82c37743d93d43af9f180d1e7be8935b636bbc7bb0e9627394da7e3b611338e2"
    )
    with zipfile.ZipFile(archive) as legacy:
        for name in ["solver", "judge"]:
            (tmp_path / f"{name}.js").write_bytes(legacy.read(f"vrptw/src/{name}.js"))
    assert DEV_SEEDS == tuple(range(2026121901, 2026121907))
    script = """
        const s = require('./solver.js'), j = require('./judge.js')
        const cases = JSON.parse(process.argv[1]).map(seed => {
            const instance = s.instance(seed, 24)
            const routes = s.solve(instance, s.strong, seed + 111, 20)
            return {instance, routes, ...j.score(instance, routes)}
        })
        console.log(JSON.stringify(cases))
    """
    archived = subprocess.check_output(
        ["node", "-e", script, json.dumps(DEV_SEEDS)], cwd=tmp_path
    )
    migrated = evaluate(DEV_SEEDS)
    for old, new in zip(json.loads(archived), migrated["cases"], strict=True):
        assert old["instance"] == new["instance"]
        assert old["routes"] == new["routes"]
        assert old["valid"] and new["valid"]
        assert old["vehicles"] == new["vehicles"]
        assert abs(old["distance"] - new["distance"]) < 1e-7
        print(new["id"], new["seed"], new["vehicles"], new["distance"], new["routes"])
