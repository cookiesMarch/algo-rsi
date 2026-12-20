"""Run trusted local Python snapshots. Only the host brokers judge/solver calls."""

import ctypes
import json
import math
import os
import select
import subprocess
import sys
import sysconfig
import tempfile
import time
from collections.abc import Callable
from pathlib import Path

from algo_rsi import cancellation

from . import environment, scope

_SANDBOX = "/usr/bin/sandbox-exec"
_CHILD = Path(__file__).resolve().with_name("child.py")
_MAX_MESSAGE = 1 << 20
_MAX_RUNS = 64
_SOLVE_SECONDS = scope.SOLVE_LIMIT
_RSS_MIB = 192


def _target(files: dict[str, str], target: str) -> str:
    name, _, fn = target.partition(":") if isinstance(target, str) else ("", "", "")
    if (
        name not in files
        or not name.endswith(".py")
        or not all(part.isidentifier() for part in name[:-3].split("/"))
        or not fn.isidentifier()
    ):
        raise ValueError("请选择有效的项目入口，如 solver.py:solve")
    return name


def _stage(directory: Path, files: dict[str, str], exclude: str | None = None) -> None:
    directory.mkdir()
    for name, text in files.items():
        if name.endswith(".py") and name != exclude:
            path = directory / name
            path.parent.mkdir(parents=True, exist_ok=True)
            with path.open("x", encoding="utf-8") as stream:
                stream.write(text)


def _command(
    directory: Path, target: str, kind: str, dependency_site: Path | None
) -> list[str]:
    # Resolve the uv symlink, so no project venv or user site is readable.
    python = Path(sys.executable).resolve()
    stdlib = Path(sysconfig.get_path("stdlib")).resolve()
    profile = """
(version 1)
(deny default)
(import "dyld-support.sb")
; Only the platform sandbox launcher can exec the Python interpreter.
(allow process-exec (require-all (process-attribute is-platform-binary)
                                 (literal (param "PYTHON"))))
(allow file-read* file-map-executable
    (literal (param "PYTHON")) (subpath (param "STDLIB")))
(deny file-read* file-map-executable (subpath (param "SITE")))
(allow file-read* (literal (param "CHILD")) (subpath (param "ROOT")))
"""
    extra = []
    if dependency_site is not None:
        profile += '(allow file-read* (subpath (param "VENV_SITE")))\n'
        extra = ["-D", f"VENV_SITE={dependency_site}"]
        # This site is created by the host from approved, hash-locked wheels,
        # never from a project path. Do not grant execution on the project tree.
        if (dependency_site / "numpy").is_dir():
            profile += '(allow file-map-executable (subpath (param "VENV_SITE")))\n'
    return [
        _SANDBOX,
        *extra,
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
        target,
        kind,
        str(dependency_site) if dependency_site is not None else "",
    ]


class MemoryMonitorUnavailable(ValueError):
    """The host could not enforce the project's resident memory limit."""


def _check(proc: subprocess.Popen, deadline: float, role: str, single=False) -> None:
    cancellation.check()
    if time.monotonic() >= deadline:
        raise ValueError(f"{role}运行超时")
    # Darwin's RLIMIT_AS is not a reliable memory cap. Read resident bytes
    # (second uint64_t in PROC_PIDTASKINFO) from the parent, even during I/O.
    if proc.poll() is None:
        info = (ctypes.c_uint64 * 12)()
        size = ctypes.CDLL("/usr/lib/libproc.dylib").proc_pidinfo(
            proc.pid, 4, ctypes.c_uint64(0), info, ctypes.sizeof(info)
        )
        if size != ctypes.sizeof(info):
            # On exit Darwin can drop the task just before waitpid reports it.
            try:
                proc.wait(timeout=0.05)
            except subprocess.TimeoutExpired:
                raise MemoryMonitorUnavailable("无法监测项目内存，已停止运行") from None
        # proc_taskinfo.pti_threadnum follows six uint64s and nine int32s.
        if single and ctypes.c_int32.from_buffer(info, 84).value > 1:
            raise ValueError(f"{role}仅允许单线程运行")
        if info[1] > _RSS_MIB << 20:
            raise ValueError(f"{role}内存超过 {_RSS_MIB} MiB")


def _encode(value: object) -> bytes:
    return json.dumps(
        value, ensure_ascii=False, allow_nan=False, separators=(",", ":")
    ).encode()


def _exchange(
    proc: subprocess.Popen, request: object, deadline: float, role: str, single=False
) -> list:
    pending = memoryview(_encode(request) + b"\n")
    reply = bytearray()
    while True:
        _check(proc, deadline, role, single)
        reads, writes, _ = select.select(
            [proc.stdout], [proc.stdin] if pending else [], [], 0.01
        )
        if writes:
            try:
                pending = pending[os.write(proc.stdin.fileno(), pending) :]
            except BlockingIOError:
                pass
        if reads:
            chunk = os.read(proc.stdout.fileno(), 65536)
            if not chunk:
                if proc.wait(timeout=0.2) == 2 and role == "评测器":
                    raise ValueError("数据格式错误，请检查 JSON 或 CSV")
                raise ValueError(f"{role}运行失败，请检查代码、输入与资源限制")
            reply.extend(chunk)
            if len(reply) > _MAX_MESSAGE:
                raise ValueError(f"{role}单次消息超过 1 MiB")
            if b"\n" in chunk:
                try:
                    message = json.loads(reply, object_pairs_hook=scope.unique)
                    if (
                        pending
                        or not isinstance(message, list)
                        or len(message) != 2
                        or message[0] not in ("result", "run")
                    ):
                        raise ValueError
                    _encode(message)
                except (ValueError, RecursionError, OverflowError):
                    raise ValueError(f"{role}必须返回合法 JSON") from None
                return message


def _execute(
    directory: Path,
    target: str,
    value: object,
    deadline: float,
    *,
    kind: str = "",
    seed: int = 0,
    cpu_seconds: int = 2,
    dependency_site: Path | None = None,
    run: Callable[[object], object] | None = None,
) -> object:
    role = "评测器" if kind else "求解器"
    env = {"PYTHONHASHSEED": "0"}
    numeric = dependency_site is not None and (dependency_site / "numpy").is_dir()
    if numeric:
        env.update(
            OMP_NUM_THREADS="1",
            OPENBLAS_NUM_THREADS="1",
            MKL_NUM_THREADS="1",
            VECLIB_MAXIMUM_THREADS="1",
            NUMEXPR_NUM_THREADS="1",
        )
    with subprocess.Popen(
        _command(directory, target, kind, dependency_site)
        + [str(seed), str(cpu_seconds), os.uname().release if numeric else ""],
        cwd=directory,
        # -I would ignore PYTHONHASHSEED. Keep safe paths (-P), no user
        # site (-s), no site hooks (-S), and inherit no host variables.
        env=env,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
    ) as proc:
        try:
            os.set_blocking(proc.stdin.fileno(), False)
            for count in range(_MAX_RUNS + 1):
                tag, payload = _exchange(proc, value, deadline, role, numeric)
                if tag == "result":
                    while proc.poll() is None:
                        _check(proc, deadline, role, numeric)
                        time.sleep(0.001)
                    if proc.returncode or proc.stdout.read(1):
                        raise ValueError(f"{role}进程异常结束")
                    _check(proc, deadline, role, numeric)
                    return payload
                if run is None or count == _MAX_RUNS:
                    raise ValueError(f"一次评测最多调用 {_MAX_RUNS} 次求解器")
                value = run(payload)
        finally:
            if proc.poll() is None:
                proc.kill()


def _number(value: object) -> bool:
    return (type(value) is int and abs(value) <= 2**53 - 1) or (
        type(value) is float and math.isfinite(value)
    )


def _result(value: object, direction: str) -> dict:
    actual = value.get("direction") if isinstance(value, dict) else None
    if actual in ("min", "max") and actual != direction:
        raise ValueError(f"评测器实际返回的主分方向为 {actual}，与实验定义冲突")
    required = {"valid", "score", "direction", "metrics", "feedback"}
    if not (
        isinstance(value, dict)
        and value.keys() - {"artifacts"} == required
        and type(value["valid"]) is bool
        and value["direction"] == direction
        and (_number(value["score"]) if value["valid"] else value["score"] is None)
    ):
        raise ValueError("请检查评测结果字段、有效性、有限得分与优化方向")
    metrics = value["metrics"]
    if not (
        isinstance(metrics, dict)
        and len(metrics) <= 64
        and all(k.strip() and len(k) <= 64 and _number(v) for k, v in metrics.items())
    ):
        raise ValueError("metrics 须为扁平的有限数字字典")
    if not isinstance(value["feedback"], str) or len(value["feedback"]) > 512:
        raise ValueError("feedback 须为不超过 512 字的字符串")
    artifacts = value.setdefault("artifacts", {})
    if not isinstance(artifacts, dict) or len(_encode(artifacts)) > 65536:
        raise ValueError("artifacts 须为 64 KiB 以内的 JSON 字典")
    proof = artifacts.get("feasibility")
    if (
        value["valid"]
        and isinstance(proof, dict)
        and proof.get("checked") is True
        and proof.get("passed") is not True
    ):
        raise ValueError("可行性检查未通过，评测结果不能标为有效")
    return value


def evaluate(
    files: dict[str, str],
    entry: str,
    evaluator: str,
    data: str,
    direction: str,
    *,
    pristine: dict[str, str] | None = None,
    solver_seconds: int = scope.SOLVE_LIMIT,
    dependency_site: Path | None = None,
    fixture_outputs: tuple | None = None,
    solve_times: list[float] | None = None,
) -> dict:
    """Give the judge only the selected dataset and pristine Python modules.

    Each run(payload) starts a fresh candidate with just that JSON value and
    its Python files. No raw dataset or evaluator is staged in the solver tree.
    In judge self-tests, the host instead supplies declared outputs in call order.
    """
    if sys.platform != "darwin" or not os.access(_SANDBOX, os.X_OK):
        raise ValueError("项目评测需要 macOS sandbox-exec，已停止运行")
    try:
        scope.tree(files)
        if pristine is None:
            pristine = files
        else:
            scope.tree(pristine)
        long_run = dependency_site is not None and environment.check_execution(
            pristine, files, entry, evaluator, data, direction, dependency_site
        )
        if long_run or (
            type(solver_seconds) is int and solver_seconds > scope.SOLVE_LIMIT
        ):
            scope.check(
                long_run
                and type(solver_seconds) is int
                and 1 <= solver_seconds <= environment.NUMERIC_SECONDS,
                "单次求解时限与登记的任务不匹配",
            )
            seconds = solver_seconds
        else:
            seconds = min(
                _SOLVE_SECONDS, scope.solve_limit({"solverSeconds": solver_seconds})
            )
        source = _target(files, entry)
        judge = _target(files, evaluator)
        if source == judge or files[judge] != pristine.get(judge):
            raise ValueError("评测器须独立且与原始项目一致")
        if (
            direction not in ("min", "max")
            or not isinstance(data, str)
            or data not in files
            or files[data] != pristine.get(data)
            or Path(data).suffix.lower() not in (".json", ".csv")
        ):
            raise ValueError("请指定优化方向及与原始项目一致的 JSON 或 CSV 数据")
        with tempfile.TemporaryDirectory(dir="/private/tmp") as temp:
            root = Path(temp)
            _stage(root / "judge", pristine)
            if fixture_outputs is None:
                _stage(root / "solver", files, exclude=judge)
            deadline = time.monotonic() + 15 + (seconds if long_run else 0)

            calls = 0

            def run(payload):
                nonlocal calls
                calls += 1
                if fixture_outputs is not None:
                    if calls > len(fixture_outputs):
                        raise ValueError("示例输出不足，评测器仍需调用 run(payload)")
                    return fixture_outputs[calls - 1]
                started = time.monotonic()
                try:
                    return _execute(
                        root / "solver",
                        entry,
                        payload,
                        min(deadline, started + seconds),
                        cpu_seconds=seconds if long_run else 2,
                        dependency_site=dependency_site,
                    )
                finally:
                    if solve_times is not None:
                        solve_times.extend((started, time.monotonic()))

            result = _execute(
                root / "judge",
                evaluator,
                files[data],
                deadline,
                kind=Path(data).suffix.lower(),
                dependency_site=dependency_site,
                run=run,
            )
            output = _result(result, direction)
            if fixture_outputs is not None and calls != len(fixture_outputs):
                raise ValueError("示例输出未全部使用，请检查评测器调用顺序与次数")
            if output["valid"] and not calls:
                raise ValueError("评测器必须实际调用 run(payload) 才能给出有效分数")
            return output
    except (OSError, subprocess.SubprocessError, UnicodeError, RecursionError):
        raise ValueError("项目运行失败，请检查隔离环境、路径和资源限制") from None
