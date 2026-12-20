"""Restricted P00 views and a fresh draft backed by a server-side snapshot."""

import json
import re
from copy import deepcopy
from hashlib import sha256
from uuid import uuid4

from . import generated, gh_study, history, intake, recheck, scope, timed

# The original demo judge reports distance from a reference as its primary
# score. Editing the problem text cannot make that score blind.
_LOCAL_ONLY = {"cd3ec475609b5b2cb2c5b8193bca957e235203a013d1f9070d5a5919538129d7"}
# Protect registered benchmark rules in the design assistant, where a user
# can otherwise approve explicitly selected read-only source for sending.
_DESIGNER_PROTECTED = {
    "9a2c3a7fc77181f62af8df6b09b5432ec6783a5e987200cd100324a74dd10abb",  # Circle
    "cdff4c6015f78634fe1418b876cc3bebb379bf98e8e68db66404b5077ee803f1",  # GH1000
}
DRAFT_FIELDS = ("title", "description", "goal", "constraints", "soft")
_EDITABLE = {"title", "description", "soft"}
_REFERENCE = re.compile(
    r"\b(?:bks|gap|packomania)\b|已知(?:最佳|参考值)|参考(?:解|值)\s*[:=：]",
    re.IGNORECASE,
)


def original(folder):
    try:
        record = history.load(folder)
        files = history.snapshot(folder, record)
        cfg = record["config"]
        p00 = history.select(folder, record, "P00")
        scope.check(p00["sources"] == history.changed(files, cfg))
        scope.check(
            all(
                files[k]
                for k in [
                    cfg["development"],
                    cfg["evaluator"].partition(":")[0],
                    cfg["entry"].partition(":")[0],
                ]
            )
        )
        scope.check(not cfg["test"] or files[cfg["test"]])
        scope.preview(files, cfg)
    except (KeyError, OSError, ValueError, TypeError, AttributeError, IndexError):
        raise ValueError(
            "原始 P00 快照、输入或版本证据缺失或校验失败，无法读取或复用"
        ) from None
    return record, files


def view(record, files):
    cfg = record["config"]
    chosen = scope._chosen(files, cfg)
    # Only solver files, previously selected modules and explicitly authorized
    # read-only interfaces. Other Python modules may contain protected checks.
    readable = set(chosen) | {cfg["entry"].partition(":")[0]}
    for name, source in (
        (record.get("proposalContext") or {}).get("interfaces", {}).items()
    ):
        if name.endswith(".py") and files.get(name) == source:
            readable.add(name)
    protected = {cfg["development"], cfg["test"], cfg["evaluator"].partition(":")[0]}
    scope.check(not readable.intersection(protected), "历史权限与受保护文件冲突")
    return {
        "files": {key: files[key] for key in sorted(readable)},
        "targets": cfg["targets"],
        "spans": {key: [a, b] for spans in chosen.values() for a, b, key in spans},
        "protectedCount": len(files) - len(readable),
    }


def _reference_text(cfg):
    return any(
        _REFERENCE.search(str(cfg.get(k, "")))
        for k in ("description", "goal", *scope.DEFINITION_TEXT)
    )


def draft(record, files):
    cfg = {k: v for k, v in record["config"].items() if k in scope.FIELDS}
    native = gh_study.registered(files, cfg)
    if record.get("study", {}).get("workers") and "strategy.json" in files:
        scope.check(native, "原登记环境不匹配，请恢复该实验的运行版本")
    env = intake.dependency_info(files, cfg)
    legacy = bool(block_reason(files, cfg))
    checks = (
        ("rsi-checks.json" in files or bool(recheck.examples(files, cfg)))
        and not native
        and not timed.matches(files, cfg)
    )
    return {
        "snapshot": uuid4().hex,
        "config": deepcopy(cfg),
        "files": view(record, files)["files"],
        "entries": [cfg["entry"], cfg["evaluator"]],
        "targets": list(cfg["targets"]),
        "bound": generated.identified(files),
        "intake": {"environment": env, "configured": sorted(cfg), "issues": []},
        "reused": True,
        "reuse": {
            "strategy": deepcopy(record["strategy"]),
            "checks": checks,
            "legacy": legacy,
            "review": _reference_text(cfg),
            "limit": record["limit"],
        },
    }


def draft_fields(config, projected):
    from algo_rsi.definition import definition_text

    display = config | definition_text(config) | projected
    return {key: display.get(key, "") for key in DRAFT_FIELDS}


def validate_definition(meta, config):
    if not meta["fixedRules"]:
        return config
    from algo_rsi.definition import definition_text

    original = meta["config"]
    original_text = definition_text(original)
    view = meta["draft"]
    result = config.copy()
    for key, label in (("goal", "优化目标"), ("constraints", "硬约束")):
        if key not in config:
            if key in original:
                result[key] = original[key]
            continue
        if key == "goal" and not view[key]:
            continue
        accepted = [view[key]]
        if key in original:
            accepted.append(original[key])
        scope.check(
            any(config[key] == text for text in accepted),
            f"{label}已变化，当前固定评测器尚未验证该定义。请恢复原规则，或修改项目评测器后重新导入并自测。",
        )
        if key in original:
            result[key] = original[key]
        elif (
            original_text[key] and result.get("description") != original["description"]
        ):
            result[key] = original_text[key]
        else:
            result.pop(key)
    if (
        original_text["constraints"]
        and "constraints" not in result
        and result.get("description") != original["description"]
    ):
        result["constraints"] = original_text["constraints"]
    return result


def same_execution(config, original, *, narrowed=False):
    editable = _EDITABLE | ({"targets", "solverSeconds"} if narrowed else set())
    return {"searchGuards": {}} | {
        k: v for k, v in config.items() if k not in editable
    } == {"searchGuards": {}} | {k: v for k, v in original.items() if k not in editable}


def validate(meta, files, body):
    old, cfg = meta["config"], body["config"]
    fields = ("entry", "evaluator", "test", "development", "direction")
    scope.check(
        all(old[k] == cfg.get(k) for k in fields),
        "复用草稿的入口、数据集与评测规则须保持一致",
    )
    narrowed = "allowedTargets" in meta
    if narrowed:
        scope.validate_narrowing(files, cfg, old)
    else:
        targets = cfg.get("targets")
        scope.check(
            isinstance(targets, list) and all(k in old["targets"] for k in targets),
            "复用草稿不能扩大原始可改范围",
        )
    if meta.get("nativeSearch") or timed.matches(files, old):
        scope.check(
            same_execution(cfg, old, narrowed=narrowed),
            "登记任务须保持原始实验定义",
        )
    if meta["reuse"]["checks"]:
        scope.check(
            body.get("examples") in (None, []), "复用草稿仅使用本机保存的自测样例"
        )
        return body | {
            "examples": json.loads(
                files["rsi-checks.json"], object_pairs_hook=scope.unique
            )
            if "rsi-checks.json" in files
            else recheck.examples(files, old)
        }
    return body


def designer_local(files):
    # A previously selected judge can still be in read-only sources after
    # changing the evaluator, so cover each Python file in the submitted tree.
    protected = _LOCAL_ONLY | _DESIGNER_PROTECTED
    return any(
        sha256(text.encode()).hexdigest() in protected
        for name, text in files.items()
        if name.lower().endswith(".py")
    )


def block_reason(files, config):
    judge = files.get(config["evaluator"].partition(":")[0], "")
    if sha256(judge.encode()).hexdigest() in _LOCAL_ONLY:
        return "原评分会透露参考值，仅允许本地预检。请改用新版盲搜示例。"
    return ""
