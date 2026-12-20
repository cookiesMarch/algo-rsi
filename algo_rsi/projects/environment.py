"""Recreate an approved project's wheel-only environment from the local uv cache."""

import hashlib
import re
import shutil
import subprocess
import sys
import tempfile
import tomllib
from contextlib import contextmanager
from pathlib import Path
from typing import NamedTuple

from algo_rsi.experiment.records import digest

# Wheel hashes from the platform's uv.lock. Native wheels are specifically
# for CPython 3.12 on macOS 14+ arm64. Never trust a project's own index or hashes.
_NUMERIC = {
    "numpy==2.5.5": "a3856a97e48ed8371c680fb04120b99fbcc29f2076ebe6dc3deb34f77947c5ca",
    "scipy==1.18.1": "7bbf207c4453ce1ad2e00b17313852b33310b83090c2311bdaf97f93c0380d12",
}
NUMERIC_SECONDS = 200
# One 90s proposal, one full solve, 15s for the judge and 5s for dispatch.
TURN_SECONDS = 90 + NUMERIC_SECONDS + 20


class _Profile(NamedTuple):
    contract: tuple[str, str, str, str]
    local_metrics: frozenset[str]
    dependencies: tuple[str, ...]
    unordered_rows: str | None = None
    # Reviewed, single-threaded tasks that invoke the solver exactly once.
    independent_solve: bool = False

    def result_key(self, evaluation):
        """Exact multiset of numeric rows produced by this reviewed judge."""
        if not self.unordered_rows:
            return None
        rows = evaluation.get("artifacts", {}).get(self.unordered_rows)
        return tuple(sorted(map(tuple, rows))) if rows is not None else None


# Digest of the reviewed solver, judge, helper modules and development input.
# A dependency declaration alone never grants a longer run.
_CIRCLE = _Profile(
    ("solver.py:solve", "judge.py:evaluate", "dev.json", "max"),
    frozenset({"bks", "signedGapPct"}),
    dependencies=tuple(sorted(_NUMERIC)),
    unordered_rows="circles",
    independent_solve=True,
)
_LONG_TASKS = {
    "d824071401ef6f58ca5704b5f687a4adb6860cc15269bbe924925825f37eaf9d": _CIRCLE,
    # Same reviewed task without the helper optimizer or SciPy.
    "9d7d23f31c8bd19d1718328d489cc6b9207918d7a157c4b7f7576e57d8f551cb": _CIRCLE._replace(
        dependencies=("numpy==2.5.5",)
    ),
}
_WHEELS = {
    **_NUMERIC,
    "idna==3.22": "31a31af1332d71003834bba75d6ace36b5c68932a27e803d745d3fb0e78988e4",
    "packaging==26.4": "81383611a09c1bc0b08b76e0fd5829d7c6824c65b27a6aee339da133f4233ea2",
}
_PIN = re.compile(r"([a-zA-Z0-9][a-zA-Z0-9_.-]*)==([0-9]+(?:\.[0-9]+)*)")


def _dependencies(files):
    manifest = tomllib.loads(files.get("pyproject.toml", ""))
    project = manifest.get("project", {})
    if not isinstance(project, dict):
        raise TypeError("pyproject.toml 的 project 须为表")
    dynamic = project.get("dynamic", [])
    if not isinstance(dynamic, list) or "dependencies" in dynamic:
        raise ValueError("pyproject.toml 须静态声明 project.dependencies")
    pins = project.get("dependencies", [])
    if not isinstance(pins, list):
        raise TypeError("pyproject.toml 的 project.dependencies 须为数组")
    packages = {}
    for pin in pins:
        match = _PIN.fullmatch(pin.strip()) if isinstance(pin, str) else None
        if match is None:
            raise ValueError(
                "project.dependencies 须使用 package==版本，不支持 URL、路径或额外选项"
            )
        name, version = match.groups()
        name = re.sub(r"[-_.]+", "-", name.lower())
        if name in packages:
            raise ValueError(f"project.dependencies 重复声明 {name}")
        packages[name] = f"{name}=={version}"
    return sorted(packages.values())


def describe(files) -> dict:
    try:
        pins = _dependencies(files)
    except tomllib.TOMLDecodeError as error:
        return {"dependencies": [], "error": f"pyproject.toml 格式错误 · {error}"}
    except (TypeError, ValueError, RecursionError) as error:
        return {"dependencies": [], "error": str(error)}
    unsupported = set(pins) - _WHEELS.keys()
    if unsupported:
        return {
            "dependencies": pins,
            "error": "未登记可信离线 wheel · " + "、".join(sorted(unsupported)),
        }
    if "scipy==1.18.1" in pins and "numpy==2.5.5" not in pins:
        return {"dependencies": pins, "error": "SciPy 还需声明 numpy==2.5.5"}
    return {"dependencies": pins, "error": ""}


def _profile(files):
    for key, profile in _LONG_TASKS.items():
        data = profile.contract[2]
        staged = {k: v for k, v in files.items() if k.endswith(".py") or k == data}
        if digest(staged) == key:
            return profile
    return None


def fixed_seconds(files):
    info = describe(files)
    if (
        not info["error"]
        and (profile := _profile(files))
        and tuple(info["dependencies"]) == profile.dependencies
    ):
        return NUMERIC_SECONDS
    return None


def long_task(config):
    return "solverSeconds" in config.get("environment", {})


def turn_seconds(config):
    return TURN_SECONDS - NUMERIC_SECONDS + config["environment"]["solverSeconds"]


def authorize(files, config):
    if long_task(config):
        profile = _profile(files)
        signature = config["environment"]
        # Search guard thresholds enter proposal context. Keep reference
        # metrics local even if someone adds them to an imported manifest.
        if profile and profile.local_metrics.intersection(
            config.get("searchGuards", {})
        ):
            raise ValueError("本地参考指标不能作为搜索保护指标")
        if (
            not profile
            or signature.get("protocol") != "uv-numeric-v1"
            or signature.get("dependencies") != list(profile.dependencies)
            or signature.get("threads") != 1
            or profile.contract
            != tuple(
                config[k] for k in ("entry", "evaluator", "development", "direction")
            )
            or config.get("test")
            or type(signature["solverSeconds"]) is not int
            or type(config.get("solverSeconds", NUMERIC_SECONDS)) is not int
            or not 1 <= signature["solverSeconds"] <= NUMERIC_SECONDS
            or signature["solverSeconds"] != config.get("solverSeconds", NUMERIC_SECONDS)
            or any(
                k.partition("#")[0] != profile.contract[0].partition(":")[0]
                for k in config["targets"]
            )
        ):
            raise ValueError("请保留登记任务的求解入口、评测规则、数据和固定时限")


def sampling_profile(files, config):
    if not long_task(config):
        return None
    authorize(files, config)
    return _profile(files)


def check_execution(
    pristine: dict[str, str],
    candidate: dict[str, str],
    entry: str,
    evaluator: str,
    data: str,
    direction: str,
    site: Path,
) -> bool:
    source = entry.partition(":")[0]
    profile = _profile(pristine)
    return (
        profile is not None
        and profile.contract == (entry, evaluator, data, direction)
        and all(
            (site / pin.partition("==")[0]).is_dir() == (pin in profile.dependencies)
            for pin in _NUMERIC
        )
        and candidate == pristine | {source: candidate.get(source)}
    )


def _uv(
    uv: str, root: Path, args: list[str], error: str, *, requirements: str = ""
) -> None:
    try:
        subprocess.run(
            [uv, "--no-config", "--offline", "--no-python-downloads", *args],
            cwd=root,
            env={},
            input=requirements,
            text=True,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=12,
            check=True,
        )
    except (OSError, subprocess.SubprocessError):
        raise ValueError(
            "uv 无法准备独立环境，请检查本机 Python 和可信 wheel 缓存"
        ) from None


def _site_digest(site: Path, native=()) -> str:
    # uv rewrites installation bookkeeping. Freeze the files visible to the
    # import machinery and project code, including package data and metadata.
    visible = {}
    for path in sorted(site.rglob("*")):
        if (
            path.is_symlink()
            or path.suffix == ".pth"
            or (
                path.suffix in {".so", ".dylib"}
                and path.relative_to(site).parts[0] not in native
            )
        ):
            raise ValueError("项目 wheel 包含链接、启动脚本或原生扩展")
        if path.is_file():
            rel = path.relative_to(site)
            content = path.read_bytes()
            if rel.parent.suffix == ".dist-info" and rel.name == "RECORD":
                content = b"\n".join(
                    row for row in content.splitlines() if not row.startswith(b"../")
                )
            visible[rel.as_posix()] = hashlib.sha256(content).hexdigest()
    return digest(visible)


@contextmanager
def _environment(files):
    description = describe(files)
    if description["error"]:
        raise ValueError(description["error"])
    pins = description["dependencies"]
    signature = {"protocol": "uv-offline-v1", "dependencies": pins}
    if not pins:
        yield signature, None
        return
    native = [pin.partition("==")[0] for pin in pins if pin in _NUMERIC]
    if native:
        signature.update(protocol="uv-numeric-v1", threads=1)
        if seconds := fixed_seconds(files):
            signature.update(solverSeconds=seconds)
    uv = shutil.which("uv")
    if not uv:
        raise ValueError("项目依赖需要本机 uv")
    python = Path(sys.executable).resolve()
    with tempfile.TemporaryDirectory(dir="/private/tmp", prefix="rsi-uv-") as directory:
        root = Path(directory)
        venv = root / "venv"
        _uv(
            uv,
            root,
            ["venv", "--no-project", "--python", str(python), str(venv)],
            "uv 无法创建独立环境，请检查本机 Python",
        )
        interpreter = str(venv / "bin/python")
        _uv(
            uv,
            root,
            [
                "pip",
                "install",
                "--python",
                interpreter,
                "--only-binary=:all:",
                "--no-deps",
                "--link-mode",
                # Reuse validated native binaries read-only across short-lived
                # environments. macOS revalidates each newly copied dylib.
                "hardlink" if native else "copy",
                "--require-hashes",
                "--default-index",
                "https://pypi.org/simple",
                "-r",
                "-",
            ],
            "uv 无法从可信 wheel 缓存安装项目依赖 · " + "、".join(pins),
            requirements="".join(
                f"{pin} --hash=sha256:{_WHEELS[pin]}\n" for pin in pins
            ),
        )
        _uv(
            uv,
            root,
            ["pip", "check", "--python", interpreter],
            "uv 项目依赖完整性检查失败",
        )
        major, minor = sys.version_info[:2]
        site = venv / "lib" / f"python{major}.{minor}" / "site-packages"
        if not site.is_dir():
            raise ValueError("uv 未创建独立的项目依赖目录")
        signature.update(
            python=sys.version.split()[0], wheelFilesSha256=_site_digest(site, native)
        )
        yield signature, site


def prepare(files) -> dict:
    """Check local availability and freeze the installed environment identity."""
    with _environment(files) as (signature, _):
        return signature


@contextmanager
def activate(files, signature):
    """Only expose the environment if it reproduces the approved signature."""
    with _environment(files) as (observed, site):
        if "solverSeconds" in observed:
            seconds = signature.get("solverSeconds")
            if type(seconds) is int and 1 <= seconds <= observed["solverSeconds"]:
                observed["solverSeconds"] = seconds
        if signature != observed:
            raise ValueError("项目依赖环境与已确认签名不一致，请重新预检")
        yield site
