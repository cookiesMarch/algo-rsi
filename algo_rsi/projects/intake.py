"""Version 1 project intake. No project imports, calls or environment installation."""

import argparse
import ast
import csv
import io
import json
import re
import tomllib
import zipfile
from pathlib import Path

from algo_rsi import knowledge

from . import child, environment, gh_study, recheck, scope

TEMPLATE = Path(__file__).resolve().parents[2] / "examples/project-template"


def template():
    stream = io.BytesIO()
    with zipfile.ZipFile(stream, "w", zipfile.ZIP_DEFLATED) as bundle:
        for name, text in sorted(scope.directory(TEMPLATE).items()):
            bundle.writestr("rsi-starter/" + name, text)
    return stream.getvalue()


def dependency_info(files, config):
    if gh_study.registered(files, config):
        return {
            "dependencies": sorted(
                tomllib.loads(files["pyproject.toml"])["project"]["dependencies"]
            ),
            "error": "",
        }
    return environment.describe(files)


def _manifest(files):
    try:
        raw = scope.manifest(files)
        scope.project_limit(files, raw)
        for key in ("guards", "searchGuards"):
            if key in raw:
                try:
                    scope.validate_guards(raw[key])
                except ValueError as exc:
                    raise ValueError(f"{key} 的指标方向应为 min 或 max") from exc
        for key in scope.REQUIRED - {"targets", "guards"}:
            if key in raw and not isinstance(raw[key], str):
                raise ValueError(f"{key} 需要文本值")
        if raw.get("direction", "min") not in ("min", "max"):
            raise ValueError("direction 应为 min 或 max")
        targets = raw.get("targets", [])
        if not isinstance(targets, list) or not all(
            isinstance(k, str) for k in targets
        ):
            raise ValueError("targets 需要字符串数组")
        return raw
    except json.JSONDecodeError as exc:
        raise ValueError(
            f"rsi.json 第 {exc.lineno} 行 · 请检查 JSON 引号、逗号和括号"
        ) from None
    except ValueError as exc:
        raise ValueError("rsi.json · " + str(exc).removeprefix("rsi.json ")) from None


def _entry_options(files, entries, raw):
    """Only suggest public call sites. Official execution locks are applied separately."""
    choices = {"entry": [], "evaluator": []}
    judge_files = set()
    imports = set()
    for path, source in files.items():
        if not path.endswith(".py"):
            continue
        tree = ast.parse(source)
        modules = {
            node.name: node for node in tree.body if isinstance(node, ast.FunctionDef)
        }
        for stmt in tree.body:
            if isinstance(stmt, ast.ImportFrom) and stmt.module:
                imports.update(
                    f"{stmt.module.replace('.', '/')}.py:{item.name}"
                    for item in stmt.names
                )
        # Only treat a function as internal when another entry candidate
        # depends on it. A CLI wrapper or a recursive call is not evidence.
        helpers = {
            item.func.id
            for caller in modules.values()
            if _required(caller.args) in (1, 2)
            and any(isinstance(n, ast.Return) for n in knowledge._statements(caller))
            for item in ast.walk(caller)
            if isinstance(item, ast.Call)
            and isinstance(item.func, ast.Name)
            and item.func.id != caller.name
        }
        for node in modules.values():
            ref = f"{path}:{node.name}"
            if ref not in entries:
                continue
            args = node.args
            public = not node.name.startswith("_") and node.name not in helpers
            if _accepts(args, 2) and (
                raw.get("evaluator") == ref
                or (
                    (public or node.name == "evaluate")
                    and _judge_contract(node, modules)
                )
            ):
                choices["evaluator"].append(ref)
                judge_files.add(path)
            elif _accepts(args, 1) and (
                raw.get("entry") == ref
                or node.name == "solve"
                or (public and _required(args) == 1)
            ):
                choices["entry"].append(ref)
    for key, name in (("entry", "solve"), ("evaluator", "evaluate")):
        choices[key] = [
            ref
            for ref in choices[key]
            if ref == raw.get(key)
            or ref.endswith(":" + name)
            or (
                ref not in imports
                and (key != "entry" or ref.partition(":")[0] not in judge_files)
            )
        ]
    return choices


def _entry(fits, conventional):
    exact = [v for v in fits if v.endswith(":" + conventional)]
    if exact:
        return exact[0] if len(exact) == 1 else ""
    return fits[0] if len(fits) == 1 else ""


def _judge_contract(node, modules):
    fields = {"valid", "score", "direction", "metrics", "feedback"}
    pending, seen = [node], set()
    while pending:
        current = pending.pop()
        args = [arg.arg for arg in (current.args.posonlyargs + current.args.args)[:2]]
        if current in seen or len(args) != 2 or not _accepts(current.args, 2):
            continue
        seen.add(current)
        if current is node and current.name == "evaluate" and args == ["run", "data"]:
            return True
        calls_solver = any(
            isinstance(item, ast.Call)
            and isinstance(item.func, ast.Name)
            and item.func.id == args[0]
            for item in ast.walk(current)
        )
        assigned = {}
        for item in sorted(
            knowledge._statements(current), key=lambda stmt: stmt.lineno
        ):
            if (
                isinstance(item, ast.Assign)
                and len(item.targets) == 1
                and isinstance(item.targets[0], ast.Name)
            ):
                assigned[item.targets[0].id] = item.value
            if not isinstance(item, ast.Return):
                continue
            value = item.value
            if isinstance(value, ast.Name):
                value = assigned.get(value.id, value)
            if calls_solver and fields <= knowledge._fields(value).keys():
                return True
            if (
                isinstance(value, ast.Call)
                and not value.keywords
                and all(isinstance(arg, ast.Name) for arg in value.args)
                and [arg.id for arg in value.args] == args
            ):
                if isinstance(value.func, ast.Name) and value.func.id in modules:
                    pending.append(modules[value.func.id])
                elif isinstance(value.func, (ast.Attribute, ast.Name)):
                    # Both import styles can forward the complete contract.
                    return True
    return False


def _required(args):
    return len(args.posonlyargs) + len(args.args) - len(args.defaults)


def _accepts(args, count):
    positional = len(args.posonlyargs) + len(args.args)
    return (
        _required(args) <= count
        and (positional >= count or args.vararg is not None)
        and None not in args.kw_defaults
    )


def _data(files, raw, cfg, issue):
    names = [
        n
        for n in files
        if n not in ("rsi.json", "rsi-checks.json")
        and n.lower().endswith((".json", ".csv"))
    ]
    held = [
        n
        for n in names
        if re.search(r"(^|[/_.-])(test|holdout|heldout)([/_.-]|$)", n, re.IGNORECASE)
    ]
    if "test" not in raw:
        cfg["test"] = (
            held[0] if len(held) == 1 and held[0] != raw.get("development") else ""
        )
    if "development" not in raw:
        choices = [n for n in names if n not in held and n != cfg["test"]]
        likely = [
            n
            for n in choices
            if Path(n).stem.lower() in ("dev", "development", "train")
        ]
        cfg["development"] = (
            (likely if len(likely) == 1 else choices)[0]
            if len(likely) == 1 or len(choices) == 1
            else ""
        )
    for key in ("development", "test"):
        name = cfg[key]
        if name and name not in names:
            issue(key, f"rsi.json · 请将 {key} 指向存在的 JSON 或 CSV 文件")
            cfg[key] = ""
    if cfg["test"] and cfg["test"] == cfg["development"]:
        issue("development", "rsi.json · test 与 development 重复，请选择其他开发集")
        cfg["development"] = ""


def _score_directions(files, entries):
    """Resolve only returned judge contracts, never solver data or docstrings."""
    result = {}
    for path, source in files.items():
        if not path.endswith(".py") or "direction" not in source:
            continue
        tree = ast.parse(source)
        for fn in tree.body:
            if not isinstance(fn, ast.FunctionDef) or not _accepts(fn.args, 2):
                continue
            entry = f"{path}:{fn.name}"
            if entry not in entries:
                continue
            try:
                _, _, modes = knowledge._judge(fn, tree, entry, source)
            except (ValueError, RecursionError, SyntaxError):
                continue
            if modes:
                result[entry] = sorted(modes)
    return result


def inspect(files):
    scope.tree(files)
    raw = _manifest(files)
    try:
        meta = scope.inspect(files)
    except ValueError:
        # Identify the module even for tokenizer/marker diagnostics.
        for path, source in files.items():
            if path.endswith(".py"):
                try:
                    scope._spans(path, source)
                except ValueError as issue:
                    raise ValueError(
                        str(issue) if path in str(issue) else f"{path} · {issue}"
                    ) from None
        raise
    cfg = meta["config"]
    issues = []

    def issue(key, reason):
        issues.append({"field": key, "message": reason})

    options = _entry_options(files, meta["entries"], raw)
    for key, fn, n in (("entry", "solve", 1), ("evaluator", "evaluate", 2)):
        if key not in raw:
            cfg[key] = _entry(options[key], fn)
        ref = cfg[key]
        if ref and ref not in meta["entries"]:
            issue(key, f"rsi.json · {key} 找不到 {ref[:70]}，请重新选择函数")
            cfg[key] = ""
            continue
        if not ref:
            issue(
                key,
                "选择求解函数"
                if key == "entry"
                else "选择固定评测器，或让 AI 实验设计师协助定义",
            )
            continue
        name, member = ref.split(":")
        node = next(
            node
            for node in ast.parse(files[name]).body
            if isinstance(node, ast.FunctionDef) and node.name == member
        )
        if not _accepts(node.args, n):
            issue(key, f"{name} 第 {node.lineno} 行 · {member} 应能接受 {n} 个位置参数")
    solver = cfg["entry"].partition(":")[0]
    if solver and solver == cfg["evaluator"].partition(":")[0]:
        issue("evaluator", "求解函数和评测器要放在不同文件中")
    _data(files, raw, cfg, issue)
    if not cfg["development"]:
        if not any(i["field"] == "development" for i in issues):
            issue("development", "选择开发集，或添加 dev.json / dev.csv")
    else:
        name = cfg["development"]
        try:
            child._data(Path(name).suffix.lower(), files[name])
        except json.JSONDecodeError as exc:
            issue("development", f"{name} 第 {exc.lineno} 行 · 请修复 JSON 格式")
        except (ValueError, csv.Error, RecursionError, OverflowError):
            issue("development", f"{name} · 检查重复字段、表头及每行列数")
    if "targets" not in raw and solver and solver != cfg["evaluator"].partition(":")[0]:
        blocks = [t for t in meta["targets"] if t.startswith(solver + "#block:")]
        cfg["targets"] = blocks or [cfg["entry"].replace(":", "#function:")]
    if cfg["targets"]:
        try:
            scope.preview(files, cfg)
        except ValueError as exc:
            issue("scope", f"请重新选择修改范围 · {exc}")
            cfg["targets"] = []
    else:
        issue("scope", "请勾选允许修改的函数或代码块")
    if "title" not in raw:
        heading = re.search(r"^#\s+([^\n]+)", files.get("README.md", ""), re.MULTILINE)
        if heading:
            cfg["title"] = heading[1].strip()[:80]
    by_entry = _score_directions(files, set(meta["entries"]))
    modes = by_entry.get(cfg["evaluator"], [])
    # Keep scope.inspect's legacy API default for callers that pass config
    # straight to preflight. It is not evidence for a goal or UI selection.
    analysis_config = cfg
    if "direction" not in raw and cfg["evaluator"]:
        if len(modes) == 1:
            cfg["direction"] = modes[0]
        else:
            analysis_config = cfg | {"direction": ""}
            issue("direction", "未识别到唯一主分方向，请核对评测器的返回值")
    metrics = []
    judge, _, function = cfg["evaluator"].partition(":")
    if judge and judge in files:
        fn = next(
            n
            for n in ast.parse(files[judge]).body
            if isinstance(n, ast.FunctionDef) and n.name == function
        )
        for node in knowledge._statements(fn):
            if not isinstance(node, ast.Return):
                continue
            for key, value in knowledge._fields(node.value).items():
                if key == "metrics" and isinstance(value, ast.Dict):
                    metrics.extend(
                        k.value
                        for k in value.keys
                        if isinstance(k, ast.Constant)
                        and isinstance(k.value, str)
                        and k.value
                        and len(k.value) <= 64
                    )
    info = knowledge.summarize(files, analysis_config)
    for key in ("description", "goal"):
        if not cfg[key]:
            cfg[key] = info[key][:1000]
        if not cfg[key]:
            issue(key, "补全问题描述" if key == "description" else "确认主分与优化方向")
    for fact in info["facts"]:
        if fact["kind"] == "conflict":
            issue("direction", fact["source"] + " · " + fact["text"])
    env = dependency_info(files, cfg)
    if env["error"]:
        issue("dependencies", "pyproject.toml · " + env["error"][:180])
    return meta | {
        "intake": {
            "version": 1,
            "configured": sorted(raw),
            "entryOptions": options,
            "scoreDirections": by_entry,
            "metrics": list(dict.fromkeys(metrics))[:24],
            "constraints": info["constraints"],
            "examples": recheck.examples(files, cfg)
            if "rsi-checks.json" not in files
            else [],
            "issues": issues,
            "environment": env,
            "facts": [f for f in info["facts"] if f["kind"] != "conflict"][:24],
        }
    }


def validate_test(files, config):
    """Judge tests need no mutation region, solver execution or holdout parsing."""
    entries = scope.inspect(files)["entries"]
    solver, judge = config.get("entry"), config.get("evaluator")
    scope.check(
        solver in entries
        and judge in entries
        and solver.partition(":")[0] != judge.partition(":")[0],
        "请选择不同文件的求解与评测入口",
    )
    scope.check(config.get("direction") in ("min", "max"), "请选择评分方向")
    data = config.get("development")
    held = scope.manifest(files).get("test")
    scope.check(
        isinstance(data, str)
        and data in files
        and data.lower().endswith((".json", ".csv"))
        and data not in ("rsi.json", "rsi-checks.json", config.get("test"), held),
        "请使用开发集自测，不可选择独立测试集",
    )


def main():
    parser = argparse.ArgumentParser(description="本地静态检查，无需启动服务")
    parser.add_argument("directory", type=Path)
    args = parser.parse_args()
    try:
        meta = inspect(scope.directory(args.directory))
    except (OSError, ValueError, RecursionError) as exc:
        parser.exit(1, str(exc) + "\n")
    print(
        json.dumps(
            {"config": meta["config"], "intake": meta["intake"]},
            ensure_ascii=False,
            indent=2,
        )
    )
    return int(bool(meta["intake"]["issues"]))


if __name__ == "__main__":
    raise SystemExit(main())


def guard_definitions(files, config, study):
    """Display hints only. Never execute the evaluator to obtain metric labels."""
    if study:
        return gh_study.guard_definitions(study)
    name, _, entry = config.get("evaluator", "").partition(":")
    if not name or name not in files or not entry:
        return {}
    try:
        tree = ast.parse(files[name])
    except (ValueError, SyntaxError, RecursionError):
        return {}
    keys, labels = set(), {}
    for node in tree.body:
        if (
            isinstance(node, ast.Assign)
            and isinstance(node.value, ast.Dict)
            and any(
                isinstance(t, ast.Name) and t.id == "METRIC_LABELS"
                for t in node.targets
            )
        ):
            labels = {
                key.value: val.value.strip()
                for key, val in zip(node.value.keys, node.value.values, strict=True)
                if isinstance(key, ast.Constant)
                and isinstance(key.value, str)
                and isinstance(val, ast.Constant)
                and isinstance(val.value, str)
                and 0 < len(val.value.strip()) <= 60
            }
        if isinstance(node, ast.FunctionDef) and node.name == entry:
            for statement in knowledge._statements(node):
                if isinstance(statement, ast.Return):
                    metrics = knowledge._fields(statement.value).get("metrics")
                    if isinstance(metrics, ast.Dict):
                        keys.update(
                            k.value
                            for k in metrics.keys
                            if isinstance(k, ast.Constant) and isinstance(k.value, str)
                        )
    # A metric name alone cannot establish its unit or aggregation.
    goal = config.get("goal", "")
    terms = {"peak_error": "单点最大绝对误差", "lost": "缺货总件数", "vehicles": "车次"}
    result = {}
    for key in sorted(keys):
        label = labels.get(key)
        source = "METRIC_LABELS"
        if not label and terms.get(key) and terms[key] in goal:
            label = terms[key]
            source = "目标描述与评测器指标推断"
        if label:
            result[key] = {
                "label": label,
                "group": key,
                "scope": "metric",
                "index": None,
                "count": None,
                "source": f"{name} · {source}",
            }
    return result
