"""Only trusted, explicitly registered local Python packages can run."""

import ast
import re
from dataclasses import dataclass
from functools import cached_property
from pathlib import Path
from typing import Protocol, runtime_checkable

from algo_rsi.adapters import vrptw

ROOT = Path(__file__).resolve().parents[1]
DEFAULT = "vrptw"
MAX_DATA_BYTES = 65536


class Adapter(Protocol):
    """Trusted application code. Candidate modules run only in the evaluator process."""

    TARGET: str
    SIGNATURE: str
    GOAL: str
    INSTRUCTIONS: str
    BASELINE_RULE: object
    FIXTURE_RULES: tuple
    DEV_SEEDS: tuple[int, ...]

    def project(self, root: Path) -> dict: ...
    def locate(self, files: dict[str, str]) -> dict: ...
    def plan(self, goal: str, *, check_depot: bool = True) -> dict: ...
    def evaluate(self, seeds: list[int]) -> dict: ...
    def compare(self, a: dict, b: dict) -> int: ...
    def first_change(self, parent: dict, child: dict) -> dict | None: ...
    def feedback_for(
        self, aid: str, rule: object, before: dict, after: dict, /
    ) -> dict: ...
    def assess(
        self, baseline: dict, candidate: dict, seeds: list[int], regression: dict
    ) -> dict: ...


@runtime_checkable
class DatasetAdapter(Protocol):
    def plan(
        self, goal: str, *, check_depot: bool = True, dataset: list[dict] | None = None
    ) -> dict: ...
    def validate_dataset(self, dataset: object) -> list[dict]: ...
    def parse_dataset(self, format: str, text: str) -> list[dict]: ...


@dataclass(frozen=True)
class Problem:
    id: str
    title: str
    description: str
    adapter: Adapter
    metric_types: dict[str, tuple[type, ...]]

    @property
    def dataset_formats(self) -> tuple[str, ...]:
        return ("json", "csv") if isinstance(self.adapter, DatasetAdapter) else ()

    @property
    def upload(self) -> DatasetAdapter:
        if isinstance(self.adapter, DatasetAdapter):
            return self.adapter
        raise ValueError("unsupported_dataset")

    @cached_property
    def function(self) -> ast.FunctionDef:
        return ast.parse(self.adapter.SIGNATURE + " pass").body[0]

    def check_source(self, files: dict[str, str]) -> None:
        """Reject missing, extra or changed modules before a trial or replay."""
        if (
            self.adapter.TARGET not in files
            or {
                name: text
                for name, text in files.items()
                if name != self.adapter.TARGET
            }
            != _TRUSTED[self.id]
        ):
            raise ValueError("incompatible_adapter")


def _modules(p: Problem) -> dict[str, str]:
    package = ROOT / p.id
    if not re.fullmatch(r"[a-z][a-z_0-9]*", p.id) or package.is_symlink():
        raise ValueError("unexpected_module")
    files = {}
    for path in package.glob("*.py"):
        if path.is_symlink() or not re.fullmatch(r"[a-z_][a-z_0-9]*\.py", path.name):
            raise ValueError("unexpected_module")
        name = path.relative_to(ROOT).as_posix()
        files[name] = path.read_bytes().decode()
    files.pop(p.adapter.TARGET)
    return files


_REGISTRY = {}
if (ROOT / "scheduling/adapter.py").is_file():
    from scheduling import adapter as scheduling

    _REGISTRY["scheduling"] = Problem(
        "scheduling",
        "单机排程",
        "一台机器依次加工不同工时和权重的作业，安排加工顺序。",
        scheduling,
        {"weightedCompletion": (int,)},
    )
_REGISTRY[DEFAULT] = Problem(
    DEFAULT,
    "车辆路径与时间窗",
    "从仓库出发服务所有客户，遵守车辆容量和时间窗并按时回仓。",
    vrptw,
    {"vehicles": (int,), "distance": (int, float)},
)

_TRUSTED = {p.id: _modules(p) for p in _REGISTRY.values()}


def resolve(scenario: str) -> Problem:
    if not isinstance(scenario, str) or scenario not in _REGISTRY:
        raise ValueError("unknown_scenario")
    return _REGISTRY[scenario]


def parse_dataset(scenario: str, format: str, text: str) -> list[dict]:
    problem = resolve(scenario)
    if format not in problem.dataset_formats:
        raise ValueError("unsupported_dataset")
    if not isinstance(text, str) or len(text.encode()) > MAX_DATA_BYTES:
        raise ValueError("invalid_dataset")
    return problem.upload.parse_dataset(format, text)


def catalog() -> list[dict]:
    return [
        {
            "id": p.id,
            "datasetFormats": list(p.dataset_formats),
            "title": p.title,
            "description": p.description,
            "goal": p.adapter.GOAL,
            "target": p.adapter.TARGET,
            "evaluator": f"{p.id}.adapter.evaluate",
        }
        for p in _REGISTRY.values()
    ]
