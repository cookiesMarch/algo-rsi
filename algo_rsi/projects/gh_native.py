"""Run the bundled GH1000 solver under a dedicated macOS sandbox."""

import json
import os
import subprocess
import sys
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic

from algo_rsi import cancellation

_SECONDS = 5
_SEED = 42
_PYVRP_SOURCE_SHA = {
    "solver.py": "c069468dc0d8424c7545bbc932b94e62d1eee13211f0a0e56dc10c2eca52e1b8",
    "policy.py": "e7767b9e7724906cb2bca4d856a82f07f730e6337e1150d9a51b78de31e4c6d9",
}
_DEPENDENCIES = {"pyvrp": "0.14.0", "numpy": "2.5.5", "vrplib": "2.2.0"}
_PYTHON = (
    Path(__file__).resolve().parents[3]
    / "dev-hub/.scratch/algo-rsi/gh1000-b-5s/env/bin/python"
)


class RunnerUnavailable(RuntimeError):
    """A trusted dependency or isolation mechanism could not start."""


def _command(root):
    executable = Path(os.environ.get("RSI_GH1000_PYTHON", _PYTHON)).absolute()
    python = executable.resolve()
    stdlib = python.parent.parent / "lib/python3.12"
    site = executable.parent.parent / "lib/python3.12/site-packages"
    if not (python.is_file() and stdlib.is_dir() and site.is_dir()):
        raise RunnerUnavailable("缺少已登记的 GH1000 Python 3.12 环境")
    return _sandbox_command(
        root, python, stdlib, Path(__file__).resolve(), site.resolve()
    )


def _sandbox_command(root, python, stdlib, child, site=None):
    from . import runner

    library = ' (subpath (param "SITE"))' if site is not None else ""
    profile = f"""
(version 1)
(deny default)
(import "dyld-support.sb")
(allow sysctl-read (sysctl-name "kern.ostype" "kern.hostname" "kern.osrelease"
                               "kern.version" "hw.machine"))
(allow process-exec (require-all (process-attribute is-platform-binary)
                                 (literal (param "PYTHON"))))
(allow file-read* file-map-executable
    (literal (param "PYTHON")) (subpath (param "STDLIB")){library})
(deny file-read* file-map-executable (subpath (param "DEFAULT_SITE")))
(allow file-read* (subpath (param "ROOT")) (literal (param "CHILD")))
(allow file-write* (subpath (param "SCRATCH")))
"""
    extra = []
    argv = []
    if site is not None:
        extra = ["-D", f"SITE={site}"]
        argv = [str(site)]
    return [
        runner._SANDBOX,
        *extra,
        "-D",
        f"PYTHON={python}",
        "-D",
        f"STDLIB={stdlib}",
        "-D",
        f"DEFAULT_SITE={stdlib}/site-packages",
        "-D",
        f"ROOT={root}",
        "-D",
        f"SCRATCH={root / 'scratch'}",
        "-D",
        f"CHILD={child}",
        "-p",
        profile,
        str(python),
        "-P",
        "-s",
        "-S",
        "-B",
        str(child),
        *argv,
    ]


def _validate_result(value):
    if (
        not isinstance(value, dict)
        or value.keys()
        != {"routes", "trace", "elapsed_ns", "iterations", "fixed_iterations", "seed"}
        or value["seed"] != _SEED
        or value["fixed_iterations"] is not None
        or type(value["elapsed_ns"]) is not int
        or not 0 <= value["elapsed_ns"] <= (_SECONDS + 1) * 10**9
        or type(value["iterations"]) is not int
        or value["iterations"] < 0
        or not isinstance(value["trace"], list)
        or not isinstance(value["routes"], list)
    ):
        raise ValueError("GH1000 求解器结果无效")
    stamp = -1
    distance = float("inf")
    for row in value["trace"]:
        if (
            not isinstance(row, list)
            or len(row) != 3
            or not all(type(item) is int for item in row)
            or not stamp <= row[0] <= min(_SECONDS * 10**9, value["elapsed_ns"])
            or row[0] < 0
            or not 0 <= row[1] < distance
            or not 1 <= row[2] <= 1000
        ):
            raise ValueError("GH1000 求解器时间轨迹无效")
        stamp, distance = row[:2]
    client_ids = set()
    for route in value["routes"]:
        if not isinstance(route, list) or not 1 <= len(route) <= 1000:
            raise ValueError("GH1000 求解器路线无效")
        for client in route:
            if (
                type(client) is not int
                or not 1 <= client <= 1000
                or client in client_ids
            ):
                raise ValueError("GH1000 求解器路线无效")
            client_ids.add(client)
    if value["trace"]:
        if len(client_ids) != 1000 or len(value["routes"]) != value["trace"][-1][2]:
            raise ValueError("GH1000 求解器路线与时间轨迹不一致")
    elif value["routes"]:
        raise ValueError("GH1000 求解器缺少限时可行解证据")
    return value


def solve(row: dict, source: str | None, *, deadline: float | None = None) -> dict:
    """Solve one instance. None selects the original PyVRP implementation."""
    from . import gh_policy

    if (
        not isinstance(row, dict)
        or not isinstance(row.get("raw"), str)
        or len(row["raw"]) > 120_000
        or not isinstance(row.get("sha256"), str)
        or len(row["sha256"]) != 64
    ):
        raise ValueError("GH1000 实例格式无效")
    if source is not None:
        gh_policy.validate(source)
    result = _run(
        {"raw": row["raw"], "sha256": row["sha256"], "original": source is None},
        source,
        deadline=deadline,
    )
    return _validate_result(result)


def check_environment() -> None:
    """Probe the same sandbox and package imports without any dataset."""
    try:
        if _run(None, None) != {"ready": True}:
            raise RunnerUnavailable("GH1000 运行环境预检失败")
    except ValueError:
        raise RunnerUnavailable("GH1000 运行环境预检失败") from None


def _check_deadline(deadline: float | None) -> None:
    cancellation.check()
    if deadline is not None and monotonic() >= deadline:
        raise ValueError("GH1000 搜索总时间预算已到")


def _run(request, source, *, deadline: float | None = None):
    from . import gh_policy

    _check_deadline(deadline)
    files = {}
    for name, expected in _PYVRP_SOURCE_SHA.items():
        try:
            raw = (gh_policy._ROOT / name).read_bytes()
        except OSError as exc:
            raise RunnerUnavailable(f"缺少已登记的 GH1000 源码 {name}") from exc
        if sha256(raw).hexdigest() != expected:
            raise RunnerUnavailable(f"GH1000 原版源码摘要不符 · {name}")
        files[name] = raw.decode("utf-8")
    if source is not None:
        files["policy.py"] = source
    return _run_sandbox(request, files, _command, deadline=deadline)


def _run_sandbox(request, files, sandbox_command, *, deadline=None):
    from . import runner

    _check_deadline(deadline)
    if sys.platform != "darwin" or not os.access(runner._SANDBOX, os.X_OK):
        raise RunnerUnavailable("GH1000 求解需要 macOS sandbox-exec")
    try:
        with TemporaryDirectory(dir="/private/tmp") as temp:
            root = Path(temp)
            working = root / "work"
            runner._stage(
                working,
                {
                    name: value.read_text() if isinstance(value, Path) else value
                    for name, value in files.items()
                },
            )
            scratch = root / "scratch"
            scratch.mkdir()
            command = sandbox_command(root)
            _check_deadline(deadline)
            with subprocess.Popen(
                command,
                cwd=working,
                env={
                    "PYTHONHASHSEED": "0",
                    "OMP_NUM_THREADS": "1",
                    "OPENBLAS_NUM_THREADS": "1",
                    "VECLIB_MAXIMUM_THREADS": "1",
                    "TMPDIR": str(scratch),
                },
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
            ) as proc:
                try:
                    os.set_blocking(proc.stdin.fileno(), False)
                    return _run_process(proc, request, deadline=deadline)
                finally:
                    if proc.poll() is None:
                        proc.kill()
    except OSError:
        raise RunnerUnavailable("GH1000 求解环境启动或通信失败") from None
    except subprocess.SubprocessError:
        raise ValueError("GH1000 求解进程超时") from None


def _run_process(
    proc: subprocess.Popen, request: dict | None, *, deadline: float | None = None
):
    from . import runner

    end = monotonic() + _SECONDS + 3
    if deadline is not None:
        end = min(end, deadline)
    role = "GH1000 求解器"
    try:
        if runner._exchange(proc, None, end, role) != ["result", {"ready": True}]:
            raise ValueError("GH1000 受信依赖或求解器无法导入")
    except (ValueError, subprocess.SubprocessError) as exc:
        _check_deadline(deadline)
        raise RunnerUnavailable("GH1000 沙盒、受信依赖或内存监控启动失败") from exc

    _check_deadline(deadline)
    try:
        tag, value = runner._exchange(proc, request, end, role)
    except runner.MemoryMonitorUnavailable as exc:
        raise RunnerUnavailable("GH1000 内存监控失效，已停止运行") from exc
    if (
        tag != "result"
        or proc.wait(timeout=min(0.5, max(0, end - monotonic())))
        or proc.stdout.read(1)
    ):
        raise ValueError("GH1000 求解进程异常结束")
    _check_deadline(deadline)
    return value


def _child():
    import resource
    from importlib.metadata import version

    for key, limit in (
        (resource.RLIMIT_CORE, 0),
        (resource.RLIMIT_FSIZE, 128_000),
        (resource.RLIMIT_NOFILE, 32),
        (resource.RLIMIT_CPU, 7),
    ):
        resource.setrlimit(key, (limit, limit))
    site = sys.argv[1] if len(sys.argv) > 1 else None
    if site is not None:
        sys.path.append(site)
    sys.path.append(str(Path.cwd()))
    wire = sys.stdout
    sys.stdout = sys.stderr

    def send(result):
        wire.write(json.dumps(["result", result], allow_nan=False) + "\n")
        wire.flush()

    if json.loads(sys.stdin.buffer.readline()) is not None:
        raise ValueError("unexpected startup message")
    try:
        if sys.version_info[:2] != (3, 12):
            raise ValueError("unexpected solver environment")
        if site is not None and any(
            version(name) != pin for name, pin in _DEPENDENCIES.items()
        ):
            raise ValueError("unexpected solver dependency versions")
        import solver
    except (ImportError, OSError, ValueError):
        send({"ready": False})
        return
    send({"ready": True})
    request = json.loads(sys.stdin.buffer.readline(512_000))
    send({"ready": True} if request is None else solver.solve(request))


if __name__ == "__main__":
    _child()
