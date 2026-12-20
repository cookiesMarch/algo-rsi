"""Local experiment definition shared by both input adapters and the assistant.

The two established engines keep their native signed inputs and replay formats.
"""

import ast
import difflib
import json
from dataclasses import dataclass
from pathlib import Path

from algo_rsi import feasibility, knowledge
from algo_rsi.custom import generalization, runtime
from algo_rsi.custom.strategy import validate
from algo_rsi.projects import child, generated, scope, supplement, task
from algo_rsi.projects.scope import check

RULES = "\n硬约束："
PREFERENCE = "\n软约束："


def file_adapter(inputs):
    development = "dev." + inputs["format"]
    test = "test." + inputs["testFormat"] if inputs.get("testFormat") else ""
    files = {
        "algorithm.py": inputs["algorithm"],
        "evaluator.py": inputs["evaluator"],
        development: inputs["text"],
    }
    if test:
        files[test] = inputs["testText"]
    return files, {
        **{k: inputs[k] for k in ("description", "direction", "goal")},
        "title": "自定义实验",
        "entry": "algorithm.py:solve",
        "evaluator": "evaluator.py:evaluate",
        "development": development,
        "test": test,
        "targets": ["algorithm.py#function:solve"],
        "guards": {},
    }


def definition_text(config):
    """Read structured fields and historical descriptions without mutating them."""
    problem, _, soft = config["description"].partition(PREFERENCE)
    problem, marker, hard = problem.partition(RULES)
    if not marker:
        problem, _, hard = problem.partition("\n约束：")
    return {
        "description": problem,
        "constraints": config.get("constraints", hard),
        "soft": config.get("soft", soft),
    }


def contract(files, config, strategy, limit, upload):
    """Pure view over a frozen plan. Does not change old record digests."""
    judge = config["evaluator"].partition(":")[0]
    checker = (
        judge
        if (
            generated.identified(files)
            or supplement.identified(files, config)
            or (upload and runtime.CHECK_MARKER in files.get(judge, ""))
        )
        else None
    )
    return {
        **config,
        "kind": "files" if upload else "project",
        **definition_text(config),
        "checker": checker,
        "strategy": strategy,
        "limit": limit,
        "sourceFiles": [n for n in files if n.endswith(".py")],
        "dependencies": [
            n
            for n in files
            if Path(n).name in ("pyproject.toml", "uv.lock", "requirements.txt")
        ],
        "acceptance": {
            "target": (strategy or {}).get("target"),
            "holdout": bool(config["test"]),
            "paired": upload,
            "guards": config["guards"],
            "searchGuards": config.get("searchGuards", {}),
        },
    }


def upload_contract(inputs):
    return contract(
        *file_adapter(inputs), inputs.get("strategy"), inputs["limit"], True
    )


def _bounded_baseline(value):
    if not isinstance(value, dict) or type(value.get("score")) not in (int, float):
        return None
    metrics = value.get("metrics", {})
    check(isinstance(metrics, dict) and len(metrics) <= 64)
    return {
        "score": value["score"],
        "metrics": {
            k: v
            for k, v in metrics.items()
            if len(k) <= 64
            and type(v) in (int, float)
            and not scope.is_local_reference_metric(k)
        },
    }


def _data(files, cfg, upload):
    dev, test = cfg["development"], cfg["test"]
    kind = Path(dev).suffix.lower()
    check(
        dev in files
        and dev != "rsi.json"
        and dev != test
        and kind in (".csv", ".json"),
        "请单独选择开发数据",
    )
    check(
        not test
        or (
            test in files
            and test != "rsi.json"
            and Path(test).suffix.lower() in (".csv", ".json")
        ),
        "请选择有效的独立集",
    )
    if upload:
        rows = runtime.parse_data(kind[1:], files[dev])
        if test:
            generalization.prepare(rows, Path(test).suffix.lower()[1:], files[test])
        return rows
    if test:
        task.disjoint(files, dev, test)
    if not cfg["evaluator"] or generated.identified(files):
        if test:
            generated.cases(files, test, "独立集")
        return generated.cases(files, dev, "开发集")
    data = child._data(kind, files[dev])
    return data if isinstance(data, list) else [data]


def _single_source(original, action, checker, scorer):
    # The upload interpreter runs the checker on an independent copy before scoring.
    if action == "generate":
        fn = ast.parse(scorer).body[0]
        fn.name = "evaluate"
        original = ast.unparse(fn) + "\n"
    original = original.replace("\r\n", "\n").partition(runtime.CHECK_MARKER)[0]
    source = original + runtime.CHECK_MARKER + checker.strip() + "\n"
    runtime.validate_source(source, "evaluator")
    return source


@dataclass
class Draft:
    files: dict
    config: dict
    upload: bool
    strategy: dict | None
    limit: int
    info: dict
    cases: list

    @classmethod
    def prepare(cls, body):
        files = scope.tree(body["files"])
        if body.get("upload") and "evaluator.py" in files:
            files = files | {
                "evaluator.py": files["evaluator.py"].replace("\r\n", "\n")
            }
        meta = scope.inspect(files)
        current = body["config"]
        check(isinstance(current, dict) and current.keys() <= scope.FIELDS)
        config = meta["config"] | current
        upload = body.get("upload", False)
        strategy = body.get("strategy")
        limit = body.get("limit", 2)
        check(
            type(upload) is bool and type(limit) is int and 1 <= limit <= 1000,
            "请检查调用上限",
        )
        if strategy is not None:
            validate(strategy, allow_followup=not upload)
        scope.solve_limit(config)
        scope.validate_definition_text(config)
        if upload:
            check("solverSeconds" not in config, "双文件按整批执行，不支持单次求解时限")
        entry, evaluator = config["entry"], config["evaluator"]
        check(entry in meta["entries"], "请选择求解入口")
        if upload:
            check(
                entry == "algorithm.py:solve"
                and evaluator in ("", "evaluator.py:evaluate")
            )
            check(
                config["targets"] == ["algorithm.py#function:solve"]
                and not config["guards"]
                and not config.get("searchGuards")
            )
        judge = evaluator.partition(":")[0]
        check(not evaluator or evaluator in meta["entries"], "请选择有效评测器")
        check(entry.partition(":")[0] != judge, "求解器与评测器须独立")
        scope.validate_guards(config["guards"])
        scope.validate_guards(config.get("searchGuards", {}))
        rows = _data(files, config, upload)
        check(rows, "开发集不能为空")
        baseline = _bounded_baseline(body.get("baseline"))
        view = contract(files, config, strategy, limit, upload)
        info = knowledge.summarize(files, view, baseline, development=rows)
        info["feasibility"] = feasibility.describe(files, evaluator, upload)
        if judge:
            # The dedicated control handles missing checks without repeating a question.
            info["questions"] = [
                q for q in info["questions"] if "补充约束" not in q["options"]
            ]

        targets = [
            k
            for k in meta["targets"]
            if scope.path(k) not in (judge, generated.FILENAME)
        ]
        if upload:
            targets = config["targets"]
        check(all(k in targets for k in config["targets"]), "请选择可编辑的算法代码")
        if config["targets"]:
            scope.preview(files, config)
        sample = (
            rows[0]
            if len(json.dumps(rows[0], ensure_ascii=False).encode()) <= 4096
            else None
        )
        info.update(
            guards=config["guards"],
            searchGuards=config.get("searchGuards", {}),
            evaluator=files.get(judge, ""),
            targets=targets,
            baseline=baseline,
            sample=sample,
            strategy=strategy,
            limit=limit,
            **{
                key: view[key] if key in config or view[key] else info[key]
                for key in ("constraints", "soft")
            },
        )
        return cls(files, config, upload, strategy, limit, info, rows)

    def editable_rules(self):
        source = self.info["evaluator"]
        if self.upload and runtime.CHECK_MARKER in source:
            scorer, _, checker = source.partition(runtime.CHECK_MARKER)
            fn = ast.parse(scorer).body[0]
            if isinstance(fn, ast.FunctionDef):
                fn.name = "score"
                return checker, ast.unparse(fn)
            return checker, ""
        if supplement.identified(self.files, self.config):
            return supplement.split(source)[2], ""
        if generated.identified(self.files):
            return generated.split(source)[:2]
        return "", ""

    def local(self, body):
        d = body["definition"]
        cfg = self.config | {
            k: d[k] for k in ("description", "goal", "direction", "targets")
        }
        action = body["action"]
        check(action in ("reuse", "generate", "supplement"))
        check(cfg["description"].strip() and cfg["goal"].strip(), "请补全问题与目标")
        check(
            action != "generate" or d["constraints"].strip(),
            "请说明硬约束或明确没有额外约束",
        )
        check(isinstance(body["soft"], str) and len(body["soft"]) <= 1000)
        mode = feasibility.validate_mode(body.get("checkMode", "auto"))
        if mode == "waived":
            check(
                action == "reuse" and self.info["feasibility"]["state"] == "missing",
                "已有检查时请保留原有规则",
            )
        original = definition_text(self.config)
        for field, marker, new in (
            ("constraints", RULES, d["constraints"]),
            ("soft", PREFERENCE, body["soft"]),
        ):
            explicit = field in self.config or bool(original[field])
            changed = new != self.info.get(field)
            confirmed_rule = action == "generate" and not self.info["evaluator"]
            if self.upload:
                if new and (explicit or changed or confirmed_rule):
                    cfg["description"] += marker + new
            elif explicit or (new and (changed or confirmed_rule)):
                cfg[field] = new
        if self.upload:
            check(
                len(cfg["description"]) <= 1000, "问题、硬约束和软约束合计最多 1000 字"
            )
        cfg["title"] = cfg["title"] or "自定义实验"
        files = self.files.copy()
        name, _, func = cfg["evaluator"].partition(":")
        before = files.get(name, "")
        checker, scorer = body["checker"], body["evaluator"]
        check(isinstance(checker, str) and isinstance(scorer, str))
        if action == "reuse":
            check(before and not checker and not scorer, "复用时请保持已有评测器")
        else:
            generated._rule(checker, "feasible")
            if action == "generate":
                generated._rule(scorer, "score")
                check(
                    not (cfg["guards"].keys() | cfg.get("searchGuards", {}).keys())
                    - {"cases"},
                    "新评分不含原保护指标，请保留原评测器并追加检查",
                )
            else:
                check(before and not scorer, "追加检查需要已有评测器")
            if self.upload:
                name = "evaluator.py"
                files[name] = _single_source(before, action, checker, scorer)
                cfg["evaluator"] = "evaluator.py:evaluate"
            elif action == "generate":
                check(
                    generated.FILENAME not in files or generated.identified(files),
                    "请先重命名项目中的 assistant_judge.py",
                )
                name = generated.FILENAME
                cfg["evaluator"] = generated.ENTRY
                files[name] = generated.compose(checker, scorer, d["direction"])
            else:
                if generated.identified(files):
                    _, score, direction = generated.split(before)
                    files[name] = generated.compose(checker, score, direction)
                else:
                    base = before
                    if supplement.identified(files, cfg):
                        base, func, _ = supplement.split(before)
                    files[name] = supplement.compose(base, func, checker)
                    cfg["evaluator"] = name + ":" + supplement.NAME
        if self.upload:
            runtime.validate_source(files[name].replace("\r\n", "\n"), "evaluator")
            scope.preview(files, cfg)
        else:
            if (
                files != self.files
                or "rsi.json" not in files
                or generated.identified(files)
            ):
                files["rsi.json"] = json.dumps(cfg, ensure_ascii=False, indent=2)
            scope.validate(files, cfg)
        if not body["confirmed"]:
            diff = "".join(
                difflib.unified_diff(
                    before.splitlines(keepends=True),
                    files[name].splitlines(keepends=True),
                    fromfile="修改前",
                    tofile=name,
                )
            )
            return {"diff": diff, "source": files[name]}
        return {
            "files": files,
            "checkMode": mode,
            "config": cfg,
            "upload": self.upload,
            "strategy": self.strategy,
            "limit": self.limit,
            "experiment": contract(files, cfg, self.strategy, self.limit, self.upload),
        }

    def context(self, d, body, base):
        if body["mode"] == "generate":
            if body["action"] == "supplement":
                check(self.info["evaluator"], "没有原评测器可追加检查")
            elif not self.upload:
                check(
                    not (
                        self.config["guards"].keys()
                        | self.config.get("searchGuards", {}).keys()
                    )
                    - {"cases"},
                    "不能替换带有保护指标的评测器，请追加检查",
                )
                for key, label in (("development", "开发集"), ("test", "独立集")):
                    if name := self.config[key]:
                        generated.cases(self.files, name, label)
        names = body["read"]
        sources = self.info["sources"]
        check(
            isinstance(names, list)
            and len(names) <= len(sources)
            and all(isinstance(n, str) and n in sources for n in names),
            "请核对只读文件，独立集不能发送",
        )
        check(
            not any(
                scope.REFERENCE_SOURCE.search(self.files.get(n, sources[n])) for n in names
            ),
            "选中的只读文件包含本地参考指标，请取消勾选后重新预览",
        )
        check(
            type(body["sample"]) is bool
            and isinstance(body["soft"], str)
            and len(body["soft"]) <= 1000
        )
        cfg = self.config | {"targets": d["targets"]}
        regions = scope.preview(self.files, cfg)
        scope.require_blind(regions, d | {"soft": body["soft"]})
        context = base | {
            "regions": regions,
            "sources": {n: sources[n] for n in names},
            "soft": body["soft"],
            "baseline": self.info["baseline"],
            "action": body["action"],
            "input": "files" if self.upload else "project",
        }
        for key in ("guards", "searchGuards"):
            context[key] = {
                name: direction
                for name, direction in cfg.get(key, {}).items()
                if not scope.is_local_reference_metric(name)
            }
        if body["sample"]:
            check(self.info["sample"] is not None, "样例过大或不可用")
            context["sample"] = self.info["sample"]
        return context
