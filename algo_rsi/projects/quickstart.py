"""Strip the local budget from a complete, published quickstart package."""

import json
from hashlib import sha256
from pathlib import Path

from algo_rsi.custom.strategy import BOUNDS, validate
from algo_rsi.experiment.records import digest
from algo_rsi.limits import MAX_SEARCH_CALLS

from . import local_bks, scope

BUDGET_FILE = "rsi-budget.json"

# Pin both filesets when regenerating the published packages. Importing a local
# envelope does not participate in any of the original project trust checks.
_PACKAGES = (
    (
        "circle-packing",
        "try-circle",
        "circle",
        (
            "a7ab601c66996d83e81263118583493d3842cb8a376f2e08dcf1a545472dea3b",
            # Also accept the published starter before its title and text changed.
            "3cf9f8dcfd90ce2a33d35ac3491e16eb3e162ed9d2017ca518e1f02d2faefc2f",
        ),
        "88250ddfee47ade85f53a02475bae1ab6f860f9fe949e424be040d9bfc37aa5e",
    ),
    (
        "vrptw",
        "gh1000-e",
        "vrptw",
        ("9928b8713a4edc772d449e47fcb7afd7b940adaada71a896c25bd879144f2c60",),
        "e81acd3f142f594538c0475f3ec57cdc3c6973257cce79ad289841628f2e7318",
    ),
)


def unwrap(files):
    """Return the project without the validated local budget file."""
    if not isinstance(files, dict) or BUDGET_FILE not in files:
        return files, None
    scope.tree(files)
    raw = files[BUDGET_FILE]
    project = {name: source for name, source in files.items() if name != BUDGET_FILE}
    return project, _ordinary_budget(raw)


def _ordinary_budget(raw):
    prefix = BUDGET_FILE + " · "
    try:
        settings = json.loads(raw, object_pairs_hook=scope.unique)
    except (ValueError, RecursionError) as error:
        raise ValueError(prefix + "请输入有效且字段唯一的 JSON") from error
    scope.check(isinstance(settings, dict) and settings, prefix + "请提供预算对象")
    for key in settings.keys() - {"limit", "strategy", "bks"}:
        raise ValueError(prefix + f"{key[:64]} 不是预算字段")
    if "bks" in settings:
        local_bks.validate(settings["bks"])
    if "limit" in settings:
        limit = settings["limit"]
        scope.check(
            type(limit) is int and 1 <= limit <= MAX_SEARCH_CALLS,
            prefix + f"limit 须为 1–{MAX_SEARCH_CALLS} 的整数",
        )
    strategy = settings.get("strategy", {})
    scope.check(isinstance(strategy, dict), prefix + "strategy 须为对象")
    flags = {"followNewBest", "qualitySearch"}
    for key, value in strategy.items():
        field = prefix + f"strategy.{key[:64]} "
        if key in BOUNDS:
            low, high, _label = BOUNDS[key]
            scope.check(
                type(value) is int and low <= value <= high,
                field + f"须为 {low}–{high} 的整数",
            )
        elif key in flags:
            scope.check(type(value) is bool, field + "须为布尔值")
        elif key == "searchMode":
            scope.check(
                value in ("native", "adaptive"), field + "须为 native 或 adaptive"
            )
        elif key == "target":
            scope.check(
                value is None
                or (type(value) in (int, float) and abs(value) <= 2**53 - 1),
                field + "须为有限数值或 null",
            )
        else:
            raise ValueError(field + "不是进化策略字段")
    if "searchMode" in strategy:
        scope.check(
            strategy.get("qualitySearch") is not False
            and not strategy.get("followNewBest"),
            prefix + "strategy.searchMode 与质量搜索或最佳版本跟进配置冲突",
        )
    if {"exploration", "exploitation", "weighted"} <= strategy.keys():
        scope.check(
            sum(strategy[key] for key in ("exploration", "exploitation", "weighted"))
            == 100,
            prefix + "strategy 的三种采样比例之和须为 100%",
        )
    if "population" in strategy:
        scope.check(
            strategy["population"]
            >= max(strategy.get("islands", 1), strategy.get("archive", 1)),
            prefix + "strategy.population 不能小于岛屿数或精英档案容量",
        )
    if BOUNDS.keys() | {"target"} <= strategy.keys():
        try:
            defaults = {"qualitySearch": True} if "searchMode" in strategy else {}
            validate(defaults | strategy, allow_followup=True)
        except ValueError as error:
            raise ValueError(prefix + str(error)) from error
    return settings


def published(name):
    """Only the pinned starter and budget may back a public replay."""
    for target, _, _, snapshots, budget_digest in _PACKAGES:
        if name == target:
            root = Path(__file__).resolve().parents[2] / "examples" / "quickstart"
            files = scope.directory(root / target)
            raw = files.pop(BUDGET_FILE)
            scope.check(
                digest(files) in snapshots
                and sha256(raw.encode()).hexdigest() == budget_digest,
                "公开项目材料已变化，请恢复仓库中的原始目录",
            )
            return files, _ordinary_budget(raw)
    raise ValueError("未登记的公开项目")


def regenerate(examples: Path):
    """Rebuild the two folders from their verified source projects and budgets."""
    for target, source, budget, snapshots, budget_digest in _PACKAGES:
        project = scope.directory(examples / source)
        raw = (examples / "budgets" / (budget + ".json")).read_bytes().decode()
        envelope = project | {BUDGET_FILE: raw}
        scope.check(
            digest(project) in snapshots
            and sha256(raw.encode()).hexdigest() == budget_digest,
            f"快速开始材料发生变化：{target}",
        )
        _ordinary_budget(raw)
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
