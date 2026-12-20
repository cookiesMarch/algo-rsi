"""Build edit spans from a frozen text tree. All other bytes are immutable."""

import ast
import io
import itertools
import json
import re
import tokenize
import unicodedata
from pathlib import Path, PurePosixPath

from algo_rsi.experiment.records import digest

EXTENSIONS = {
    ".py",
    ".json",
    ".csv",
    ".toml",
    ".md",
    ".txt",
    ".lock",
    ".yaml",
    ".yml",
    ".ini",
    ".cfg",
}
SKIP = {"__pycache__", "node_modules", "venv", "env", "build", "dist"}
MARKER = re.compile(
    r"#\s*EVOLVE-BLOCK-(START|END)(?:\s*:?\s*\[?([A-Za-z_][\w.-]*)\]?)?\s*$"
)
REQUIRED = {
    "title",
    "description",
    "goal",
    "direction",
    "entry",
    "evaluator",
    "development",
    "test",
    "targets",
    "guards",
}
DEFINITION_TEXT = {"constraints", "soft", "interface", "restrictions"}
FIELDS = REQUIRED | DEFINITION_TEXT | {"solverSeconds", "searchGuards"}
SOLVE_LIMIT = 3
PROJECT_BYTES = 4 * 1024**2
NON_CODE_BYTES = 1024**2


def _check_size(path, size, total):
    check(total <= PROJECT_BYTES, "项目文本合计不能超过 4 MiB")
    check(
        path.suffix.lower() == ".py" or size <= NON_CODE_BYTES,
        "非 Python 文件每份不能超过 1 MiB",
    )


def solve_limit(config, maximum=SOLVE_LIMIT):
    seconds = config.get("solverSeconds", maximum)
    check(
        type(seconds) is int and 1 <= seconds <= maximum,
        f"单次求解时限须为 1–{maximum} 秒的整数",
    )
    return seconds


def project_limit(files, config):
    from . import environment, gh_e

    if "solverSeconds" in config:
        maximum = environment.fixed_seconds(files)
        if not maximum and gh_e.matches(gh_e.original_snapshot(files, config), config):
            maximum = gh_e.SPEC["seconds"]
        return solve_limit(config, maximum or SOLVE_LIMIT)
    return solve_limit(config)


def check(ok, message="请核对代码库配置"):
    if not ok:
        raise ValueError(message)


def unique(items):
    result = {}
    for k, v in items:
        check(k not in result, "JSON 字段重复")
        result[k] = v
    return result


def tree(files, *, reserved=0):
    check(
        isinstance(files, dict) and 1 <= len(files) <= 256, "项目须含 1–256 个文本文件"
    )
    paths = set()
    size = reserved
    for name, value in files.items():
        check(
            isinstance(name, str)
            and len(name.encode()) <= 240
            and isinstance(value, str),
            "文件名或内容无效",
        )
        p = PurePosixPath(name)
        check(
            str(p) == name
            and not p.is_absolute()
            and p.suffix.lower() in EXTENSIONS
            and all(
                re.fullmatch(r"[\w][\w .+-]*", part)
                and not part.endswith((".", " "))
                and part not in SKIP
                for part in p.parts
            )
            and p.stem.lower()
            not in {"credentials", "secrets", "id_rsa", "auth", "passwords"},
            "文件路径或类型不支持，请排除隐藏文件与凭据文件",
        )
        key = unicodedata.normalize("NFC", name).casefold()
        check(key not in paths, "文件路径发生冲突")
        paths.add(key)
        n = len(value.encode())
        size += n
        check("\0" not in value, "须为不含空字符的 UTF-8 文本")
        _check_size(p, n, size)
    check(
        not any(str(p) in paths for key in paths for p in PurePosixPath(key).parents),
        "文件和目录同名",
    )
    return files


def directory(root: Path):
    check(root.is_dir() and not root.is_symlink(), "请指定可信的项目目录")
    files = {}
    total = 0
    for parent, dirs, names in root.walk():
        dirs[:] = [n for n in dirs if not n.startswith(".") and n not in SKIP]
        for name in names:
            path = parent / name
            if name.startswith(".") or path.suffix.lower() not in EXTENSIONS:
                continue
            check(not path.is_symlink() and path.is_file(), "不支持链接或特殊文件")
            check(len(files) < 256, "请缩小项目范围")
            size = path.stat().st_size
            _check_size(path, size, total + size)
            with path.open("rb") as stream:
                content = stream.read(PROJECT_BYTES - total + 1)
            total += len(content)
            _check_size(path, len(content), total)
            files[path.relative_to(root).as_posix()] = content.decode("utf8")
    return tree(files)


def _spans(name, src):
    lines = io.StringIO(src, newline="").readlines()
    spans = {name + "#module": (0, len(lines))}
    entries = []
    try:
        module = ast.parse(src, filename=name)
        counts = {}
        for node in module.body:
            if isinstance(node, ast.FunctionDef):
                k = name + "#function:" + node.name
                counts[k] = counts.get(k, 0) + 1
                if counts[k] == 1:
                    spans[k] = (
                        min([node.lineno] + [d.lineno for d in node.decorator_list])
                        - 1,
                        node.end_lineno,
                    )
                else:
                    spans.pop(k, None)
        entries = [name + ":" + k.split(":")[-1] for k in counts if counts[k] == 1]
        pending = None
        for token in tokenize.generate_tokens(io.StringIO(src, newline=None).readline):
            if token.type != tokenize.COMMENT or "EVOLVE-BLOCK-" not in token.string:
                continue
            match = MARKER.fullmatch(token.string)
            if not match:
                continue
            check(not token.line[: token.start[1]].strip(), "代码块标记须独占一行")
            kind, label = match.groups()
            if kind == "START":
                check(pending is None and label, "代码块须命名且不可嵌套")
                pending = (label, token.start[0])
            else:
                check(pending and label in (None, pending[0]), "代码块标记不配对")
                key = name + "#block:" + pending[0]
                check(key not in spans, "代码块名称重复")
                spans[key] = (pending[1], token.start[0] - 1)
                pending = None
        check(pending is None, "代码块缺少结束标记")
    except (SyntaxError, tokenize.TokenError, RecursionError, OverflowError) as e:
        line = getattr(e, "lineno", None)
        location = f" 第 {line} 行" if line else ""
        raise ValueError("无法解析 Python 文件 " + name + location) from e
    return spans, entries


def validate_definition_text(config):
    for name in DEFINITION_TEXT & config.keys():
        value = config[name]
        check(
            isinstance(value, str) and len(value) <= 1000,
            f"{name} 须为最多 1000 字的文本",
        )


def manifest(files):
    cfg = json.loads(files.get("rsi.json", "{}"), object_pairs_hook=unique)
    check(isinstance(cfg, dict), "rsi.json 须为 JSON 对象")
    version = cfg.pop("schemaVersion", 1)
    check(type(version) is int and version == 1, "rsi.json 的 schemaVersion 须为整数 1")
    extra = sorted(cfg.keys() - FIELDS)
    if extra:
        raise ValueError(f"rsi.json 包含未知配置项 {extra[0][:64]}")
    validate_definition_text(cfg)
    return cfg


def inspect(files):
    tree(files)
    spans = {}
    entries = []
    for name, src in sorted(files.items()):
        if name.endswith(".py"):
            parts, points = _spans(name, src)
            spans.update(parts)
            entries.extend(points)
    cfg = manifest(files)

    project_limit(files, cfg)
    datasets = [
        name
        for name in files
        if name not in ("rsi.json", "rsi-checks.json")
        and name.lower().endswith((".json", ".csv"))
        and name not in ("test.csv", "test.json", cfg.get("test"))
    ]

    def find(suffix):
        return next((entry for entry in entries if entry.endswith(suffix)), "")

    default = {
        "title": "本地项目",
        "description": "",
        "goal": "",
        "direction": "min",
        "entry": find(":solve"),
        "evaluator": find(":evaluate"),
        "development": next(
            (path for path in ("dev.json", "dev.csv") if path in datasets), ""
        ),
        "test": next((path for path in ("test.json", "test.csv") if path in files), ""),
        "targets": [],
        "guards": {},
    }
    if not default["development"] and len(datasets) == 1:
        default["development"] = datasets[0]
    return {
        "snapshot": digest(files),
        "files": files,
        "entries": entries,
        "targets": list(spans),
        "config": default | cfg,
    }


def path(key):
    return key.split("#", 1)[0]


def _chosen(files, cfg):
    choices = cfg.get("targets")
    check(
        isinstance(choices, list)
        and 1 <= len(choices) <= 16
        and all(isinstance(k, str) for k in choices)
        and len(choices) == len(set(choices)),
        "请选择 1–16 个不同的可改区域",
    )
    result = {}
    for name in sorted({path(k) for k in choices}):
        check(
            name in files
            and name.endswith(".py")
            and name != cfg["evaluator"].split(":")[0],
            "禁止修改评测器或非源码文件",
        )
        spans, _ = _spans(name, files[name])
        keys = [k for k in choices if path(k) == name]
        check(all(k in spans for k in keys), "所选区域不存在或发生变化")
        regions = sorted((*spans[k], k) for k in keys)
        check(
            all(a[1] <= b[0] and a[0] != b[0] for a, b in itertools.pairwise(regions)),
            "不能同时选择重叠的区域",
        )
        result[name] = regions
    return result


def preview(files, cfg):
    result = {}
    for name, regions in _chosen(files, cfg).items():
        lines = io.StringIO(files[name], newline="").readlines()
        for a, b, k in regions:
            result[k] = "".join(lines[a:b])
    return result


def target_options(files, cfg):
    """Return regions contained in the current authorization on the original tree."""
    options = []
    for name, chosen in _chosen(files, cfg).items():
        spans, _ = _spans(name, files[name])
        for key, (start, end) in spans.items():
            if any(
                key == parent
                or (
                    a <= start <= end <= b
                    and (parent.endswith("#module") or (a, b) != (start, end))
                    and not key.endswith("#module")
                )
                for a, b, parent in chosen
            ):
                options.append(key)
    return options


def validate_narrowing(files, cfg, original):
    chosen = _chosen(files, cfg)
    allowed = set(target_options(files, original))
    check(
        all(key in allowed for spans in chosen.values() for _, _, key in spans),
        "可改区域须在原授权范围内",
    )


def unchanged_outside(original, updated, cfg):
    """Match locked segments in files that contain editable regions."""
    before = _chosen(original, cfg)
    after = _chosen(updated, cfg)

    def locked(source, regions):
        lines = io.StringIO(source, newline="").readlines()
        start = 0
        for a, b, key in regions:
            yield key, lines[start:a]
            start = b
        yield None, lines[start:]

    return all(
        list(locked(original[name], regions))
        == list(locked(updated[name], after[name]))
        for name, regions in before.items()
    )


REFERENCE_SOURCE = re.compile(
    r"(?<![a-z0-9])(?:bks|signed[_-]?gap[_-]?pct)(?![a-z0-9])|已知最佳值",
    re.IGNORECASE,
)


def require_blind(regions, definition):
    check(
        not any(REFERENCE_SOURCE.search(code) for code in regions.values()),
        "可进化选区包含本地参考指标，请移除相关代码或调整选区",
    )
    check(
        not any(
            REFERENCE_SOURCE.search(str(definition.get(k, "")))
            for k in ("description", "goal", "constraints", "soft", "message")
        ),
        "请将参考值仅填写在本机 BKS 栏，从业务说明或讨论中移除参考指标",
    )


def is_local_reference_metric(name: str) -> bool:
    return name.casefold().replace("_", "").replace("-", "") in {"bks", "signedgappct"}


def validate_guards(guards):
    check(
        isinstance(guards, dict)
        and len(guards) <= 32
        and all(
            isinstance(k, str) and 0 < len(k) <= 80 and v in ("min", "max")
            for k, v in guards.items()
        ),
        "请检查保护指标",
    )


def validate(files, cfg, *, replay=False):
    from . import generated

    check(isinstance(cfg, dict) and REQUIRED <= cfg.keys() <= FIELDS | {"environment"})
    project_limit(files, cfg)
    validate_definition_text(cfg)
    for k in REQUIRED - {"targets", "guards"}:
        v = cfg[k]
        check(
            isinstance(v, str)
            and (v.strip() or k == "test")
            and len(v) <= (80 if k == "title" else 1000)
        )
    check(cfg["direction"] in ("min", "max"))
    validate_guards(cfg["guards"])
    validate_guards(cfg.get("searchGuards", {}))
    generated.validate(files, cfg)
    points = inspect(files)["entries"]
    check(
        all(cfg[k] in points for k in ("entry", "evaluator"))
        and cfg["entry"].split(":")[0] != cfg["evaluator"].split(":")[0],
        "运行和评测入口须为不同文件中的函数",
    )
    dev, test = cfg["development"], cfg["test"]
    for data in [dev] + ([test] if test else []):
        check(
            data in files
            and data != "rsi.json"
            and (replay or data != "rsi-checks.json")
            and data.lower().endswith((".json", ".csv"))
            and files[data].strip(),
            "请选择有效的数据文件",
        )
    if test:
        from .task import disjoint

        disjoint(files, dev, test)
    return preview(files, cfg)


def apply(files, cfg, changes, *, reserved=0):
    original = preview(files, cfg)
    check(
        isinstance(changes, dict)
        and changes
        and changes.keys() <= original.keys()
        and all(isinstance(v, str) for v in changes.values()),
        "修改超出了授权范围",
    )
    updated = files.copy()
    expected = original.copy()
    for name, regions in _chosen(files, cfg).items():
        lines = io.StringIO(files[name], newline="").readlines()
        for a, b, k in reversed(regions):
            if k not in changes:
                continue
            body = changes[k]
            if body and not body.endswith("\n") and b < len(lines):
                body += "\n"
            expected[k] = body
            lines[a:b] = [body]
        updated[name] = "".join(lines)
    check(updated != files, "候选没有改动")
    check(preview(updated, cfg) == expected, "实际差异超出可改范围")
    check(
        cfg["entry"]
        in _spans(cfg["entry"].split(":")[0], updated[cfg["entry"].split(":")[0]])[1],
        "入口函数已丢失",
    )
    return tree(updated, reserved=reserved)
