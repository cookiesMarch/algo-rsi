"""Trusted ALNS C baseline only. No holdout, candidate code or model requests."""

import json
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import judge
import solver


def original(row):
    result = solver.solve(dict(row, original=True))
    return {"check": judge.check(row, result), "result": result}


def main():
    root = Path(__file__).resolve().parent
    cases = json.loads((root / "dev.json").read_text())
    hashes = json.loads((root / "sources.json").read_text())["sha256"]
    judge.require(
        len(cases) == 6
        and [r["name"] for r in cases] == list(hashes)[:6]
        and all(hashes[r["name"]] == r["sha256"] for r in cases),
        "开发集摘要或顺序不符",
    )
    with ProcessPoolExecutor(max_workers=6) as pool:
        rows = list(pool.map(original, cases))
    print(json.dumps({"seconds": 5, "seed": 42, "baseline": rows}))


if __name__ == "__main__":
    main()
