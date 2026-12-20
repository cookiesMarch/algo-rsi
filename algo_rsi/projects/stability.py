"""Offline paired evaluation of a frozen winner. No new proposals or tuning."""

import argparse
import json
import platform
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
from pathlib import Path

from algo_rsi.experiment.records import digest, now, save

from . import gh_b, gh_e, gh_e_runner, history
from .gh_native import RunnerUnavailable
from .scope import check


def _inputs(folder):
    r = history.load(folder)
    check(
        r["status"] == "completed"
        and r["study"] == gh_e.spec(r.get("config", {}))
        and r["frozen"] == r["best"]
        and r["frozen"] != "P00"
        and isinstance((r.get("testReport") or {}).get("passed"), bool),
        "仅复测已完成独立复评的冻结开发最佳版本",
    )
    files = history.snapshot(folder, r)
    gh_e.require_original(files, r["config"])
    sources = {
        label: history.select(folder, r, label)["sources"]
        for label in ("P00", r["frozen"])
    }
    initial = history.changed(files, r["config"])
    check(sources["P00"] == initial)
    for label, source in sources.items():
        check(source.keys() == initial.keys())
        complete = files | source
        check(gh_e.matches(complete, r["config"]))
        sources[label] = {name: complete[name] for name in gh_e.MODULES}
        gh_e_runner.validate(sources[label])
    cases = {
        name: gh_b._cases(files, r["config"], test=name == "holdout")
        for name in ("development", "holdout")
    }
    return r, sources, cases


def _plan(r, sources, seeds):
    check(
        1 <= len(seeds) <= 20
        and all(type(n) is int and 0 < n < 2**31 for n in seeds)
        and len(set(seeds)) == len(seeds),
        "请预先指定不重复的求解种子",
    )
    return {
        "schema": 1,
        "id": r["id"],
        "record": digest(r),
        "snapshot": r["snapshot"],
        "sources": {label: digest(source) for label, source in sources.items()},
        "baseline": "P00",
        "winner": r["frozen"],
        "workers": gh_e.SPEC["workers"],
        "seconds": r["study"]["seconds"],
        "seeds": seeds,
    }


def _caps(rows):
    return (
        [None] * gh_e.SPEC["workers"]
        if rows is None
        else [row["vehicles"] if row["valid"] else None for row in rows]
    )


def _batch(cases, source, seed, base, seconds=5):
    def solve(case, cap):
        # Never relax the constraint after a missing baseline.
        if base is not None and cap is None:
            return gh_b._invalid(case, "原版无有效路线，无法确定车次上限", 0)
        try:
            return gh_e_runner.solve(
                case, source, vehicle_cap=cap, seed=seed, **gh_e._timing(seconds)
            )
        except RunnerUnavailable:
            raise
        except (ValueError, OSError, RuntimeError) as exc:
            return gh_b._invalid(case, "求解异常 · " + type(exc).__name__, 0)

    with ThreadPoolExecutor(max_workers=gh_e.SPEC["workers"]) as pool:
        return list(pool.map(solve, cases, _caps(base)))


def _verify(cases, rows, seed, base, seconds=5):
    for case, row, cap in zip(cases, rows, _caps(base), strict=True):
        check(row["name"] == case["name"])
        if "evidence" not in row:
            check(
                row.get("valid") is False
                and row.get("distance") is None
                and row.get("vehicles") is None
                and row.get("routes") == []
                and row.get("runtime_ns") == 0
                and row.get("feedback"),
                "缺少求解证据",
            )
            continue
        check(base is None or cap is not None, "缺少配对车次上限")
        gh_e_runner.replay_row(
            case, row, vehicle_cap=cap, seed=seed, **gh_e._timing(seconds)
        )


def _compare(base, candidate):
    if not all(row["valid"] for row in base + candidate):
        return None

    def verified(rows):
        return [r | {"seed": r["observation"]["seed"]} for r in rows]

    return gh_e._judge().compare(verified(base), verified(candidate))


def _read(path):
    check(not path.is_symlink() and path.is_file(), "缺少复测记录")
    return json.loads(path.read_bytes())


def _directory(data, key):
    check(isinstance(key, str) and history.ID.fullmatch(key))
    root = data / "stability"
    folder = root / key
    check(not root.is_symlink() and not folder.is_symlink())
    return folder


def run(data, key, seeds):
    folder = _directory(data, key)
    r, sources, cases = _inputs(data / "projects" / key)
    plan = _plan(r, sources, seeds)
    gh_e_runner.check_environment()
    folder.mkdir(parents=True, mode=0o700, exist_ok=False)
    modules = (gh_e_runner, gh_e_runner.gh_e_child, gh_b, gh_e)
    plan.update(
        started=now(),
        python=platform.python_version(),
        system=platform.platform(),
        runner={
            m.__name__: sha256(Path(m.__file__).read_bytes()).hexdigest()
            for m in modules
        },
    )
    save(folder / "plan.json", plan)
    hashes = {}
    for seed in seeds:
        for dataset, batch in cases.items():
            base = None
            for label, source in sources.items():
                name = f"{dataset}-{seed}-{label}.json"
                try:
                    rows = _batch(
                        batch, source, seed, base, **gh_e._timing(plan["seconds"])
                    )
                except RunnerUnavailable:
                    save(
                        folder / "blocked.json",
                        {"batch": name, "reason": "隔离环境不可用", "time": now()},
                    )
                    raise
                receipt = {
                    "plan": digest(plan),
                    "version": label,
                    "seed": seed,
                    "dataset": dataset,
                    "finished": now(),
                    "rows": rows,
                }
                save(folder / name, receipt)
                hashes[name] = digest(receipt)
                print(
                    name, "valid", sum(row["valid"] for row in rows), now(), flush=True
                )
                base = rows
    save(folder / "manifest.json", {"plan": digest(plan), "batches": hashes})


def verify(data, key):
    from .stability_stats import group

    folder = _directory(data, key)
    r, sources, cases = _inputs(data / "projects" / key)
    plan = _read(folder / "plan.json")
    fixed = _plan(r, sources, plan["seeds"])
    check(all(plan[k] == value for k, value in fixed.items()), "冻结配置发生改变")
    manifest = _read(folder / "manifest.json")
    check(manifest["plan"] == digest(plan))
    report = fixed | {"manifest": digest(manifest), "started": plan["started"]}
    for dataset, batch in cases.items():
        pairs = []
        for seed in plan["seeds"]:
            base = None
            for label in sources:
                name = f"{dataset}-{seed}-{label}.json"
                receipt = _read(folder / name)
                check(
                    digest(receipt) == manifest["batches"][name]
                    and receipt["plan"] == manifest["plan"]
                    and receipt["dataset"] == dataset
                    and receipt["version"] == label
                    and receipt["seed"] == seed,
                    "配对批次发生改变",
                )
                rows = receipt["rows"]
                _verify(batch, rows, seed, base, **gh_e._timing(plan["seconds"]))
                if base is None:
                    base = rows
                else:
                    pairs.append((seed, base, rows))
        summary = group(pairs)
        for row, (_, base, candidate) in zip(summary["rows"], pairs, strict=True):
            check_result = _compare(base, candidate)
            if check_result is not None:
                check(
                    row["baseline"] == check_result["baselineDistance"]
                    and row["candidate"] == check_result["distance"]
                    and (row["gain"] is None) == bool(check_result["vehicleBreaches"]),
                    "统计与原始评测器不符",
                )
        report[dataset] = summary
        print(dataset, "verified", len(pairs), now(), flush=True)
    path = folder / "verified.json"
    stored = {"report": report, "digest": digest(report)}
    if path.exists():
        check(_read(path) == stored, "复测报告与证据不符")
    else:
        save(path, stored)
    return report


def view(data, record):
    if (
        record.get("study") != gh_e.spec(record.get("config", {}))
        or record.get("status") != "completed"
    ):
        return None
    try:
        folder = _directory(data, record["id"])
        if not (folder / "verified.json").exists():
            return None
        entry = _read(folder / "verified.json")
        report = entry["report"]
        manifest = _read(folder / "manifest.json")
        if (
            entry["digest"] == digest(report)
            and report["record"] == digest(record)
            and report["manifest"] == digest(manifest)
            and manifest["plan"] == digest(_read(folder / "plan.json"))
            and report["winner"] == record["frozen"]
        ):
            return report
    except (TypeError, KeyError, ValueError, OSError, RecursionError):
        pass
    return None


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("run", "verify"))
    parser.add_argument("--data-dir", required=True, type=Path)
    parser.add_argument("--id", required=True)
    parser.add_argument("--seeds", nargs="+", type=int)
    args = parser.parse_args()
    if args.action == "run" and args.seeds:
        run(args.data_dir, args.id, args.seeds)
    elif args.action == "verify" and not args.seeds:
        verify(args.data_dir, args.id)
    else:
        parser.error("只在首次运行时指定种子")
