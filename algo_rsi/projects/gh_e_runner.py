"""Run ALNS under a host deadline and verify published routes outside the sandbox."""

import json
import os
import select
import subprocess
import sys
import sysconfig
import tempfile
import zlib
from base64 import b64decode, b64encode
from binascii import Error as Base64Error
from itertools import pairwise
from math import isqrt
from pathlib import Path
from time import monotonic, monotonic_ns

from algo_rsi.experiment.records import digest

from . import gh_b, gh_e, gh_e_child, runner
from .gh_native import RunnerUnavailable
from .scope import check, unique

_LIMIT_NS = 5_000_000_000
_SEED = gh_e_child.DEFAULT_SEED
_CHILD = Path(__file__).with_name("gh_e_child.py").resolve()
_MAX_EVIDENCE = gh_e_child.MAX_FRAME * gh_e_child.MAX_PUBLISHES
_PROFILE = {
    "iterations",
    "stale_iterations",
    "max_stale_iterations",
    "accepted_moves",
    "accepted_worse",
    "observed_improvements",
    "compliant_improvements",
    "initial_distance",
    "initial_vehicles",
    "first_feasible_s",
    "best_observed_s",
    "best_compliant_s",
} | {
    prefix + "_" + suffix
    for prefix in (
        "init",
        "construct",
        "destroy",
        "repair",
        "local",
        "accept",
        "destroy_random",
        "destroy_worst",
        "destroy_related",
        "destroy_segment",
        "repair_cheapest",
        "repair_regret",
        "local_two_opt",
        "local_relocate",
        "local_swap",
    )
    for suffix in ("calls", "seconds", "improvements", "failures")
}


def validate(files):
    """Validate only the three authorized modules. Registration checks other files."""
    for name in gh_e_child.MODULES:
        gh_e_child.validated_code(files.get(name + ".py"), name)


def _command(directory):
    if sys.platform != "darwin" or not os.access(runner._SANDBOX, os.X_OK):
        raise RunnerUnavailable("ALNS 完整算法进化需要 macOS sandbox-exec")
    python = Path(sys.executable).resolve()
    stdlib = Path(sysconfig.get_path("stdlib")).resolve()
    profile = """
(version 1)
(deny default)
(import "dyld-support.sb")
(deny network*)
(deny process-fork)
(deny file-write*)
(allow process-exec (require-all (process-attribute is-platform-binary)
                                 (literal (param "PYTHON"))))
(allow file-read* file-map-executable
    (literal (param "PYTHON")) (subpath (param "STDLIB")))
(deny file-read* file-map-executable (subpath (param "SITE")))
(allow file-read* (literal (param "CHILD")) (subpath (param "ROOT")))
"""
    return [
        runner._SANDBOX,
        "-D",
        f"PYTHON={python}",
        "-D",
        f"STDLIB={stdlib}",
        "-D",
        f"SITE={stdlib}/site-packages",
        "-D",
        f"CHILD={_CHILD}",
        "-D",
        f"ROOT={directory}",
        "-p",
        profile,
        str(python),
        "-P",
        "-s",
        "-S",
        "-B",
        str(_CHILD),
    ]


def _stream(proc, request, start_ns, end_ns):
    payload = memoryview(runner._encode([*request, start_ns]) + b"\n")
    partial = bytearray()
    frames = []
    while True:
        if monotonic_ns() >= end_ns:
            return frames, "timeout"
        try:
            runner._check(proc, float("inf"), "ALNS 求解器")
        except runner.MemoryMonitorUnavailable as exc:
            raise RunnerUnavailable("ALNS 内存监测失效，已停止运行") from exc
        except ValueError:
            return [], "memory"
        reads, writes, _ = select.select(
            [proc.stdout],
            [proc.stdin] if payload else [],
            [],
            max(0, min(0.01, (end_ns - monotonic_ns()) / 1e9)),
        )
        if writes:
            try:
                payload = payload[os.write(proc.stdin.fileno(), payload) :]
            except BlockingIOError:
                pass
            except BrokenPipeError:
                return [], "execution"
        if not reads:
            continue
        data = os.read(proc.stdout.fileno(), gh_e_child.MAX_FRAME)
        elapsed_ns = monotonic_ns() - start_ns
        if elapsed_ns > _LIMIT_NS or start_ns + elapsed_ns > end_ns:
            return frames, "timeout"
        if not data:
            return [], "execution"
        partial.extend(data)
        while (pos := partial.find(b"\n")) >= 0:
            if (
                payload
                or pos > gh_e_child.MAX_FRAME
                or len(frames) > gh_e_child.MAX_PUBLISHES
            ):
                return [], "format"
            try:
                message = json.loads(partial[:pos], object_pairs_hook=unique)
                if type(message) is not list or len(message) != 2:
                    raise ValueError
                tag, value = message
                if tag not in ("route", "done", "limit"):
                    raise ValueError
            except (ValueError, RecursionError, TypeError):
                return [], "format"
            del partial[: pos + 1]
            frames.append((tag, elapsed_ns, value))
            if tag == "limit" or len(partial) and tag == "done":
                return [], "format"
            if tag == "done":
                # Only the trusted child writes terminal frames. Waiting on
                # waitpid here would introduce a race at the five-second edge.
                return frames, None
        if len(partial) > gh_e_child.MAX_FRAME:
            return [], "format"


def _run(files, request, deadline=None, limit_ns=_LIMIT_NS):
    limit_ns = min(limit_ns, _LIMIT_NS)
    if deadline is not None and monotonic() >= deadline:
        return [], "timeout", 0
    try:
        with tempfile.TemporaryDirectory(dir="/private/tmp") as scratch:
            directory = Path(scratch) / "algorithm"
            runner._stage(
                directory,
                {name + ".py": files[name + ".py"] for name in gh_e_child.MODULES},
            )
            with subprocess.Popen(
                _command(directory),
                cwd=directory,
                env={"PYTHONHASHSEED": "0"},
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
            ) as proc:
                try:
                    os.set_blocking(proc.stdin.fileno(), False)
                    startup = monotonic() + 3
                    if deadline is not None:
                        startup = min(startup, deadline)
                    try:
                        ready = runner._exchange(proc, None, startup, "ALNS 运行环境")
                        if ready != ["result", {"ready": True}]:
                            raise ValueError("ALNS 环境未就绪")
                    except (ValueError, subprocess.SubprocessError) as exc:
                        if deadline is not None and monotonic() >= deadline:
                            return [], "timeout", 0
                        raise RunnerUnavailable(
                            "ALNS 沙盒、解释器或内存预检失败"
                        ) from exc
                    if request is None:
                        return [], None, 0
                    start = monotonic_ns()
                    cutoff = start + limit_ns
                    if deadline is not None and cutoff > int(deadline * 1e9):
                        return [], "timeout", 0
                    frames, status = _stream(proc, request, start, cutoff)
                    return frames, status, min(limit_ns, monotonic_ns() - start)
                finally:
                    if proc.poll() is None:
                        proc.kill()
    except (OSError, subprocess.SubprocessError) as exc:
        raise RunnerUnavailable("ALNS 沙盒无法启动或通信失败") from exc


def check_environment():
    """Probe the same isolated interpreter without a dataset or candidate."""
    _run(dict.fromkeys((module + ".py" for module in gh_e_child.MODULES), ""), None)


def _profile(value):
    if type(value) is not dict or len(value) > 96:
        return {}
    return {
        key: item
        for key, item in value.items()
        if key in _PROFILE and type(item) in (int, float) and 0 <= item <= 2**53 - 1
    }


def _accepted(case, routes, stamp, xy, seed):
    if not gh_e_child._wire_routes(routes):
        raise ValueError("路线格式不符或遗漏客户")
    distance = 0
    for route in routes:
        last_x, last_y = xy[0]
        for client in [*route, 0]:
            x, y = xy[client]
            distance += isqrt(100 * ((x - last_x) ** 2 + (y - last_y) ** 2))
            last_x, last_y = x, y
    observation = {
        "trace": [[stamp, distance, len(routes)]],
        "routes": routes,
        "seed": seed,
        "fixed_iterations": None,
    }
    gh_e._judge().check(case, observation)
    return [stamp, distance, len(routes)]


def _select(
    case, parsed, frames, profile, runtime_ns, status, vehicle_cap, *, seed=_SEED
):
    evidence = []
    physical_trace, compliant_trace = [], []
    physical, compliant = None, None
    reason = "求解器未提交可行路线"
    rejected = None
    for stamp, routes in frames:
        try:
            point = _accepted(case, routes, stamp, parsed[1], seed)
        except ValueError as exc:
            if physical is None and rejected is None:
                reason = str(exc)
                rejected = [stamp, routes]
            continue
        physical_better = physical is None or point[1] < physical_trace[-1][1]
        compliant_better = (vehicle_cap is None or point[2] <= vehicle_cap) and (
            compliant is None or point[1] < compliant_trace[-1][1]
        )
        if physical_better:
            physical = routes
            physical_trace.append(point)
        if compliant_better:
            compliant = routes
            compliant_trace.append(point)
        if physical_better or compliant_better:
            evidence.append([stamp, routes])
    if physical is not None:
        result = gh_b._row(
            case,
            {
                "routes": compliant if compliant is not None else physical,
                "trace": compliant_trace if compliant is not None else physical_trace,
                "elapsed_ns": runtime_ns,
                "iterations": int(profile.get("iterations", 0)),
                "fixed_iterations": None,
                "seed": seed,
            },
            judge=gh_e._judge(),
            expected_seed=seed,
        )
        stamp, distance, vehicles = physical_trace[-1]
        observed = {
            "elapsed_ns": stamp,
            "distance": distance / 10,
            "vehicles": vehicles,
        }
    else:
        result = (
            gh_b._error(case, status, runtime_ns)
            if status is not None
            else gh_b._invalid(case, reason, runtime_ns)
        )
        observed = None
        if rejected is not None:
            evidence.append(rejected)
    return result | {
        "observed": observed,
        "profile": profile,
        "evidence": {
            "routes": _encode_evidence(evidence),
            "status": status,
            **({"seed": seed} if seed != _SEED else {}),
        },
    }


def _encode_evidence(routes):
    raw = runner._encode(routes)
    check(len(raw) <= _MAX_EVIDENCE, "ALNS 路线证据过大")
    return b64encode(zlib.compress(raw)).decode("ascii")


def _decode_evidence(value):
    check(type(value) is str and len(value) <= 2 * _MAX_EVIDENCE, "ALNS 路线证据过大")
    stream = zlib.decompressobj()
    try:
        raw = stream.decompress(b64decode(value, validate=True), _MAX_EVIDENCE + 1)
        check(
            len(raw) <= _MAX_EVIDENCE and stream.eof and not stream.unused_data,
            "ALNS 路线证据不完整或过大",
        )
        return json.loads(raw)
    except (Base64Error, zlib.error, RecursionError) as exc:
        raise ValueError("ALNS 路线证据格式错误") from exc


def solve(row, files, *, vehicle_cap=None, deadline=None, seed=_SEED, seconds=5):
    """Charge candidate initialization and search to the same host clock."""
    check(type(seconds) is int and 1 <= seconds <= 5)
    check(vehicle_cap is None or type(vehicle_cap) is int and 0 < vehicle_cap <= 1000)
    check(gh_e_child.valid_seed(seed), "ALNS 种子须为无符号 64 位整数")
    validate(files)
    parsed = gh_e._judge().parse(row)
    metadata = {key: parsed[0][key] for key in ("SERVICE_TIME", "CAPACITY", "VEHICLES")}
    frames, status, runtime_ns = _run(
        files, [[metadata, *parsed[1:]], seed, vehicle_cap], deadline, seconds * 10**9
    )
    routes = [(stamp, payload) for tag, stamp, payload in frames if tag == "route"]
    profile = next((_profile(value) for tag, _, value in frames if tag == "done"), {})
    return _select(
        row, parsed, routes, profile, runtime_ns, status, vehicle_cap, seed=seed
    )


def replay_row(row, saved, *, vehicle_cap=None, seed=_SEED, seconds=5):
    """Reapply the fixed judge and the business frontier to the saved routes."""
    check(vehicle_cap is None or type(vehicle_cap) is int and 0 < vehicle_cap <= 1000)
    check(gh_e_child.valid_seed(seed), "ALNS 种子须为无符号 64 位整数")
    try:
        evidence = saved["evidence"]
        received_seed = evidence.get("seed", _SEED)
        check(
            gh_e_child.valid_seed(received_seed) and received_seed == seed,
            "ALNS 逐例证据与复核种子不符",
        )
        runtime_ns, status = saved["runtime_ns"], evidence["status"]
        frames, profile = (
            _decode_evidence(evidence["routes"]),
            _profile(saved["profile"]),
        )
        check(
            type(runtime_ns) is int
            and type(seconds) is int
            and 1 <= seconds <= 5
            and 0 <= runtime_ns <= seconds * 10**9
            and status in (None, "timeout", "format", "memory", "execution")
            and isinstance(frames, list)
            and len(frames) <= gh_e_child.MAX_PUBLISHES
            and all(
                type(stamp) is int and 0 <= stamp <= runtime_ns for stamp, _ in frames
            )
            and all(a[0] <= b[0] for a, b in pairwise(frames))
            and (status in (None, "timeout") or not frames),
            "ALNS 回执时限或格式无效",
        )
        result = _select(
            row,
            gh_e._judge().parse(row),
            frames,
            profile,
            runtime_ns,
            status,
            vehicle_cap,
            seed=seed,
        )
        check(
            _decode_evidence(result["evidence"]["routes"]) == frames,
            "ALNS 路线证据与复核前沿不符",
        )
        result["evidence"]["routes"] = evidence["routes"]
        check(digest(result) == digest(saved), "ALNS 逐例复核与记录不符")
        return result
    except (KeyError, TypeError, IndexError, OverflowError, RecursionError) as exc:
        raise ValueError("ALNS 逐例回执无效") from exc
