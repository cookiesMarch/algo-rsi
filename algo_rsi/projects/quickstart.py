"""Strip the local budget from a complete, published quickstart package."""

import json
from hashlib import sha256
from pathlib import Path

from algo_rsi.experiment.records import digest

from . import scope

BUDGET_FILE = "rsi-budget.json"

# Pin both filesets. A budget envelope is removable only from its own original
# project, so an edited project is still subject to the ordinary import checks.
_PACKAGES = (
    (
        "circle-packing",
        "try-circle",
        "circle",
        "3cf9f8dcfd90ce2a33d35ac3491e16eb3e162ed9d2017ca518e1f02d2faefc2f",
        "6a5ac7f1b18b16a803f02e59b0218345cf12a30111d86dd51bc1e421c9240eb6",
    ),
    (
        "vrptw",
        "gh1000-e",
        "vrptw",
        "9928b8713a4edc772d449e47fcb7afd7b940adaada71a896c25bd879144f2c60",
        "920f1bdee30188810e16585893fadd6c8bfc7f6f807ed11faa38ab21a8c14cfd",
    ),
)


def unwrap(files):
    """Return the exact project and its local budget for a recognized envelope."""
    if not isinstance(files, dict) or BUDGET_FILE not in files:
        return files, None
    scope.tree(files)
    raw = files[BUDGET_FILE]
    budget_hash = sha256(raw.encode()).hexdigest()
    allowed = next(
        (project_hash for *_, project_hash, key in _PACKAGES if key == budget_hash),
        None,
    )
    if allowed is None:
        return files, None
    project = {name: source for name, source in files.items() if name != BUDGET_FILE}
    if digest(project) != allowed:
        return files, None
    return project, json.loads(raw)


def regenerate(examples: Path):
    """Rebuild the two folders from their verified source projects and budgets."""
    for target, source, budget, *_ in _PACKAGES:
        project = scope.directory(examples / source)
        raw = (examples / "budgets" / (budget + ".json")).read_bytes().decode()
        envelope = project | {BUDGET_FILE: raw}
        _, settings = unwrap(envelope)
        scope.check(settings is not None, f"快速开始材料发生变化：{target}")
        destination = examples / "quickstart" / target
        scope.check(
            not destination.exists()
            or scope.directory(destination).keys() <= envelope.keys(),
            f"请先检查快速开始目录中的额外文件：{target}",
        )
        for name, contents in envelope.items():
            path = destination / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(contents.encode())


if __name__ == "__main__":
    regenerate(Path(__file__).resolve().parents[2] / "examples")
