"""Sessions for trusted local repositories. No browser-provided host paths."""

import asyncio
import json
import logging
import os
import subprocess
import sys
from collections import OrderedDict
from copy import deepcopy
from dataclasses import dataclass
from pathlib import Path
from stat import S_ISREG
from threading import Lock, Thread
from time import monotonic
from uuid import uuid4

from algo_rsi import (
    concurrency,
    definition,
    feasibility,
    holdout_reuse,
    insights,
    preflight,
)
from algo_rsi.agent import routing, settings
from algo_rsi.agent.provider import codex
from algo_rsi.custom.strategy import BOUNDS, PRESETS
from algo_rsi.experiment.records import digest, lock, now
from algo_rsi.limits import MAX_SEARCH_CALLS

from . import (
    batch,
    business,
    environment,
    frozen,
    generated,
    gh_b,
    gh_e,
    gh_native,
    gh_study,
    history,
    intake,
    local_bks,
    overview,
    quickstart,
    recheck,
    scope,
    search,
    selftest_gate,
    showcase,
    solution_review,
    stability,
    supplement,
    timed,
)
from .scope import check

EXAMPLES = Path(__file__).resolve().parents[2] / "examples" / "projects"


def _client_full_eval(result):
    # Keep the delivered routes and observable results. The private frontier
    # is only read by offline verification and is not needed on every poll.
    artifacts = (result or {}).get("artifacts", {})
    if "instances" not in artifacts:
        return result
    rows = [
        {key: value for key, value in row.items() if key != "evidence"}
        for row in artifacts["instances"]
    ]
    return result | {"artifacts": artifacts | {"instances": rows}}


def _visible_full_record(record):
    record.pop("promptPreview", None)  # P01 receipt is available on demand.
    record["baseline"] = _client_full_eval(record["baseline"])
    for event in record["events"]:
        if "evaluation" in event:
            event["evaluation"] = _client_full_eval(event["evaluation"])
    report = record.get("testReport")
    if report:
        for name in ("baseline", "candidate"):
            report[name] = _client_full_eval(report[name])


def _run_labels(path: Path) -> dict[str, str]:
    limit = 64 * 1024
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        with os.fdopen(fd, "rb") as source:
            info = os.fstat(source.fileno())
            if not S_ISREG(info.st_mode) or info.st_size > limit:
                return {}
            data = source.read(limit + 1)
        labels = json.loads(data.decode("utf-8")) if len(data) <= limit else None
    except (OSError, ValueError, RecursionError):
        return {}
    if not isinstance(labels, dict):
        return {}
    return {
        key: value.strip()
        for key, value in labels.items()
        if history.ID.fullmatch(key)
        and isinstance(value, str)
        and value.isprintable()
        and 0 < len(value.strip()) <= 120
    }


@dataclass
class _Draft:
    snapshot: tuple | None = None
    imported: dict | None = None
    reused: dict | None = None
    pending: tuple | None = None
    pending_selftest: tuple | None = None
    local_reference: dict | None = None
    session: str = ""
    proofs: dict | None = None


@dataclass
class _Run:
    thread: Thread
    accepting: bool = True
    stopped: str | None = None


class Projects:
    def is_active(self, key):
        return key in self.runs or (key is not None and key == self.active)

    def capacity(self):
        limits = concurrency.read(self.app.data / "concurrency")
        return {
            "limits": limits,
            "maximum": concurrency.MAXIMUM,
            "activeIds": list(self.runs),
            "otherActive": bool(self.app.active or self.app.uploads.active),
        }

    @property
    def snapshot(self):
        return self._last.snapshot

    @property
    def pending(self):
        return self._last.pending

    def __init__(self, app, problem, roots):
        self.app, self.problem = app, problem
        self.root = app.data / "projects"
        self.overview = overview.Overview(app.data, problem)
        self.selftests = selftest_gate.Gate(app.data)
        self._drafts = OrderedDict()
        self._last = _Draft()
        self.run_labels = {
            self.root: _run_labels(app.data / "run-labels.json"),
            history.BUNDLED: _run_labels(history.BUNDLED / "run-labels.json"),
        }
        self.active = self.worker = None
        self.runs: dict[str, _Run] = {}
        self.local = Lock()
        self.roots = {}
        self.sources = []
        self.cache = {}
        self.holdout_usage = holdout_reuse.Usage(
            (self.root, history.BUNDLED),
            "project",
            lambda path: holdout_reuse.project_review(history.load(path.parent)),
        )
        for folder in sorted(EXAMPLES.iterdir()) if EXAMPLES.is_dir() else ():
            if not folder.is_symlink() and (folder / "rsi.json").is_file():
                cfg = json.loads((folder / "rsi.json").read_bytes())
                self.register(
                    folder.name, folder, cfg["title"], cfg["description"], True
                )
        study = scope.manifest({"rsi.json": (batch.ROOT / "rsi.json").read_text()})
        self.register(
            "gh-greedy", batch.ROOT, study["title"], study["description"], True
        )
        for i, root in enumerate(roots):
            check(root.is_dir() and not root.is_symlink(), "请检查可信目录")
            native = False
            if (root / "policy.py").is_file() and (root / "rsi.json").is_file():
                try:
                    files = scope.directory(root)
                    cfg = scope.manifest(files)
                    native = gh_study.registered(files, cfg)
                except (OSError, ValueError):
                    pass
            self.register(
                f"local-{i + 1}",
                root.resolve(),
                cfg["title"] if native else root.name,
                cfg["description"] if native else "已登记的本机目录",
                False,
            )

    def register(self, key, folder, title, description, demo):
        self.roots[key] = folder
        self.sources.append(
            {"id": key, "title": title, "description": description, "demo": demo}
        )

    def _journal(self, key):
        for root in (self.root, history.BUNDLED):
            folder = root / key
            if folder.is_dir() and not root.is_symlink() and not folder.is_symlink():
                return folder
        return None

    def folder(self, key):
        check(isinstance(key, str) and history.ID.fullmatch(key), "记录编号无效")
        if folder := self._journal(key):
            return folder
        raise self.problem(404, "找不到项目记录")

    def read_record(self, folder):
        r = history.load(folder)
        if r["status"] == "running" and not self.is_active(r["id"]):
            r.update(status="interrupted", reason="运行中断，已保留最近的版本")
        if r["mode"] == "offline":
            r["reason"] = r["reason"].replace("已用完模型调用预算", "已完成受控提案")
        if r["status"] == "running" and (job := self.runs.get(r["id"])) and job.stopped:
            r.update(stopRequested=True)
        return r

    def original(self, key):
        if isinstance(key, str) and key in showcase.RANK and not self._journal(key):
            if self.root.is_symlink() or (self.root / key).is_symlink():
                raise self.problem(404, "本机项目路径不可用")
            return showcase.starter(key)
        return frozen.original(self.folder(key))

    def can_feature(self, key):
        try:
            if self.is_active(key):
                return False
            record, files = self.original(key)
            if record["status"] != "completed":
                return False
            meta = frozen.draft(record, files)
            reuse = meta["reuse"]
            return (
                not reuse["legacy"]
                and not meta["intake"]["environment"].get("error")
                and type(reuse["limit"]) is int
                and reuse["limit"] > 0
                and isinstance(reuse["strategy"], dict)
            )
        except (
            self.problem,
            OSError,
            ValueError,
            TypeError,
            KeyError,
            IndexError,
            AttributeError,
        ):
            return False

    def summaries(self):
        rows = []
        seen = set()
        public = showcase.root()
        for root in (self.root, history.BUNDLED, public):
            if not root.is_dir() or root.is_symlink():
                continue
            for folder in root.iterdir():
                if not history.ID.fullmatch(folder.name) or folder.is_symlink():
                    continue
                if root == public and folder.name not in showcase.RANK:
                    continue
                if folder.name in seen:
                    continue
                seen.add(folder.name)
                try:
                    stat = (folder / "record.json").stat()
                    revision = (
                        stat.st_mtime_ns,
                        stat.st_ino,
                        self.is_active(folder.name),
                    )
                    if root != public:
                        for name in ("P00.json", "snapshot.json"):
                            material = folder / name
                            if material.exists():
                                info = material.lstat()
                                revision += (name, info.st_mtime_ns, info.st_ino)
                    if self.cache.get(folder, (None,))[0] != revision:
                        r = (
                            showcase.load(folder)
                            if root == public
                            else self.read_record(folder)
                        )
                        row = {
                            k: r[k]
                            for k in ("id", "status", "createdAt", "mode", "best")
                        }
                        row["title"] = self.run_labels.get(root, {}).get(
                            r["id"], r["config"]["title"]
                        )
                        row["bundled"] = root != self.root
                        if root == public:
                            row["showcase"] = True
                        if rank := showcase.RANK.get(folder.name):
                            row["featuredRank"] = rank
                        row["attempts"] = len(r["events"])
                        row["elapsed"] = r.get("elapsed")
                        if row.get("featuredRank") or (
                            root == history.BUNDLED and r.get("testReport")
                        ):
                            result = (
                                r.get("frozen") if r.get("testReport") else r["best"]
                            )
                            winner = next(
                                (e for e in r["events"] if e["id"] == result),
                                None,
                            )
                            if winner and winner.get("evaluation", {}).get("valid"):
                                row["scores"] = [
                                    r["baseline"]["score"],
                                    winner["evaluation"]["score"],
                                ]
                                if report := r.get("testReport"):
                                    row["scores"].extend(
                                        [
                                            report["baseline"]["score"],
                                            report["candidate"]["score"],
                                        ]
                                    )
                        if row["status"] == "completed":
                            row["canFeature"] = self.can_feature(folder.name)
                        self.cache[folder] = (revision, row)
                    rows.append(self.cache[folder][1])
                except (ValueError, OSError, KeyError, TypeError):
                    rows.append(
                        {
                            "title": "项目记录损坏",
                            "mode": "unknown",
                            "status": "broken",
                            "createdAt": "",
                            "id": folder.name,
                        }
                    )
        rows.sort(key=lambda r: r["createdAt"], reverse=True)
        return sorted(rows, key=lambda r: r.get("featuredRank", len(showcase.RANK) + 1))

    def read(self, path, query):
        if path == "template" and not query:
            return intake.template()
        if path == "state" and not query:
            try:
                provider = settings.configured_provider()
            except ValueError:
                provider = None  # Keep historical records available.
            with self.app.guard:
                capacity = self.capacity()
                active = self.active
            return {
                "provider": provider,
                "sources": self.sources,
                "records": self.summaries(),
                "active": active,
                **capacity,
                "available": sys.platform == "darwin"
                and os.access("/usr/bin/sandbox-exec", os.X_OK),
                "search": {
                    "bounds": BOUNDS,
                    "presets": PRESETS,
                    "maxCalls": MAX_SEARCH_CALLS,
                },
            }
        fields = (
            {"id"} if path in ("run", "stability", "frozen-source") else {"id", "pick"}
        )
        check(query.keys() == fields and all(len(v) == 1 for v in query.values()))
        key = query["id"][0]
        # Public version reads never supply the files for a new experiment.
        if (
            path in ("run", "version", "download")
            and key in showcase.RANK
            and self._journal(key) is None
        ):
            try:
                return showcase.read(path, key, query)
            except (OSError, ValueError, KeyError, TypeError):
                raise self.problem(409, "公开展示记录或版本不可用") from None
        folder = self.folder(key)
        if path == "frozen-source":
            try:
                return frozen.view(*frozen.original(folder))
            except ValueError as error:
                raise self.problem(409, str(error)) from None
        record = self.read_record(folder)
        if path == "stability":
            if report := stability.view(self.app.data, record):
                return report
            raise self.problem(404, "本实验没有已核验的复测报告")
        if path == "run":
            report = stability.view(self.app.data, record)
            review = solution_review.view(self.app.data, folder, record)
            if "checkMode" not in record or record.get("preflight", {}).get(
                "feasibility"
            ) != record.get("validation"):
                record.get("preflight", {}).pop("feasibility", None)
            cfg = record["config"]
            files = history.snapshot(folder, record)
            if "business" not in record and (view := business.project(files, cfg)):
                record["business"] = view
            if technical := self.overview.view(folder, record, files):
                record["technicalOverview"] = technical
            if report:
                record["stability"] = report
            record.pop("solutionReview", None)
            if review:
                record["solutionReview"] = review
            insights.annotate(record, folder, project=True)
            record["developmentChecks"] = recheck.development(
                files, cfg, record["baseline"], record["events"]
            )
            if points := insights.route_points(files, record):
                record["routePoints"] = points
            record["trustedBenchmark"] = "benchmark" in record["baseline"].get(
                "artifacts", {}
            ) and timed.matches(files, cfg)
            record["userRules"] = generated.identified(files) or supplement.identified(
                files, cfg
            )
            record["experiment"] = definition.contract(
                files, cfg, record.get("strategy"), record.get("limit"), False
            )
            if record.get("study", {}).get("algorithmMode") == "full":
                _visible_full_record(record)
            record.update(local_bks.view(self.app.data, key))
            if record.get("testHash") and holdout_reuse.project_review(record):
                usage = self.holdout_usage.count(record["testHash"])
                if usage and usage["count"] > 1:
                    record["holdoutReuse"] = usage
            if label := self.run_labels.get(folder.parent, {}).get(record["id"]):
                return record | {"displayTitle": label}
            return record
        if path == "version":
            return history.select(folder, record, query["pick"][0])
        if path == "download":
            return history.download(folder, record, query["pick"][0])
        raise self.problem(404, "未知的项目操作")

    def comparison_plan(self, body, *, baseline, model_seed):
        """Match model draws locally. None measures a fresh baseline normally."""
        return self._write("plan", body, comparison=(baseline, model_seed))

    def write(self, path, body):
        return self._write(path, body)

    def _write(self, path, body, *, comparison=None):
        try:
            if path in ("overview-preview", "overview"):
                with self.app.guard:
                    if self.app.closing:
                        raise self.problem(503, "工作台正在关闭")
                folder = self.folder(body.get("id"))
                return self.overview.action(
                    path, body, folder, self.read_record(folder)
                )
            with self.app.guard:
                if self.app.closing:
                    raise self.problem(503, "工作台正在关闭")
                if path == "stop" and body.keys() == {"id"}:
                    check(isinstance(body["id"], str))
                    job = self.runs.get(body["id"])
                    if not job or not job.accepting:
                        raise self.problem(409, "提案阶段已结束")
                    folder = self.root / body["id"]
                    with lock(folder / "snapshot.json"):
                        (folder / "stop.request").touch()
                        job.stopped = job.stopped or now()
                    return {"ok": True}
                if path == "start":
                    return self.start(body)
                if not self.local.acquire(blocking=False):
                    raise self.problem(409, "本地评测尚未完成")
            try:
                if path not in ("inspect", "plan", "selftest"):
                    return self.local_action(path, body, comparison=comparison)
                body = body.copy()
                tab = body.pop("draftId", None)
                check(tab is None or isinstance(tab, str) and history.ID.fullmatch(tab))
                # A fresh page owns its own draft, even for two identical uploads.
                # Legacy callers keep one replaceable import and ticket.
                key = tab or "legacy"
                if path == "inspect":
                    restore = body.pop("restore", None)
                    draft = _Draft(session=uuid4().hex, proofs={}) if tab else _Draft()
                    self._drafts.pop(key, None)
                    self._last = draft
                    meta = self.local_action(path, body, draft=draft)
                    if tab:
                        stamp = digest(
                            [
                                body,
                                draft.snapshot[1],
                                draft.imported,
                                meta["intake"]["environment"],
                                meta.get("reuse"),
                                meta.get("nativeSearch"),
                                meta.get("fixedSeconds"),
                            ]
                        )
                        check(
                            restore is None or restore == stamp,
                            "原项目内容、规则或运行环境有变化，请核对来源并重新导入",
                        )
                        meta["draftStamp"] = stamp
                    self._drafts[key] = draft
                    self._drafts.move_to_end(key)
                    while len(self._drafts) > 8:
                        self._drafts.popitem(last=False)
                    return meta
                if key not in self._drafts:
                    if tab:
                        raise self.problem(410, "草稿已过期，请重新核对项目")
                    raise ValueError("项目已变化，请重新导入")
                self._drafts.move_to_end(key)
                draft = self._last = self._drafts[key]
                draft.pending = draft.pending_selftest = None
                return self.local_action(path, body, draft=draft, comparison=comparison)
            finally:
                self.local.release()
        except BlockingIOError:
            raise self.problem(409, "评测器自测尚未完成，请重新预检") from None
        except (json.JSONDecodeError, UnicodeError, RecursionError, OverflowError):
            raise self.problem(
                400, "文件格式有误，请检查 UTF-8、JSON 与文件大小"
            ) from None
        except ValueError as error:
            if path == "verify":
                raise self.problem(409, "复算未通过，请检查记录与评测环境") from None
            raise self.problem(400, str(error)[:160]) from None

    def local_action(self, path, body, *, draft=None, comparison=None):
        if path == "inspect":
            preset = None
            if body.keys() == {"reuse"}:
                record, files = self.original(body["reuse"])
                meta = frozen.draft(record, files)
            elif body.keys() == {"id"} and body["id"] in self.roots:
                files = scope.directory(self.roots[body["id"]])
            elif body.keys() == {"files"}:
                files = body["files"]
            else:
                raise self.problem(400, "请选择项目或本地文件夹")
            if "reuse" not in body:
                files, preset = quickstart.unwrap(files)
                meta = intake.inspect(files)
                original = gh_e.original_snapshot(files, meta["config"])
                if original is not files:
                    files = original
                    meta = intake.inspect(files) | {"config": meta["config"]}
            draft.snapshot = (meta["snapshot"], files)
            native = gh_study.registered(files, meta["config"])
            fixed_batch = bool(native or timed.matches(files, meta["config"]))
            numeric_seconds = None if fixed_batch else environment.fixed_seconds(files)
            result = {
                "guardDefinitions": intake.guard_definitions(
                    files, meta["config"], native
                ),
                "fixedSeconds": 5 if fixed_batch else numeric_seconds,
            }
            stored = (
                local_bks.view(self.app.data, body["reuse"]) if "reuse" in body else {}
            )
            result["localBks"] = (
                stored["localBks"]
                if "localBks" in stored
                else local_bks.initial(
                    files, meta["config"].get("evaluator", ""), preset
                )
            )
            if preset:
                preset = {k: v for k, v in preset.items() if k != "bks"}
            if preset:
                result["quickstart"] = preset
            view = business.project(files, meta["config"])
            if view:
                result["business"] = view
            result["draft"] = frozen.draft_fields(meta["config"], view)
            result["fixedRules"] = bool(
                "reuse" in body
                or native
                or timed.matches(files, meta["config"])
                or frozen.designer_local(files)
                or scope.manifest(files).get("evaluator")
            )
            if frozen.designer_local(files):
                result["designerLocal"] = True
                if message := frozen.block_reason(files, meta["config"]):
                    result["localOnly"] = message
            # Fixed execution does not prevent narrowing an editable solver.
            if gh_study.full(native) or (
                numeric_seconds
                and not meta.get("bound")
                and meta["config"].get("targets")
            ):
                result["maxSolverSeconds"] = result["fixedSeconds"]
                result["allowedTargets"] = scope.target_options(files, meta["config"])
            if native:
                settings = json.loads(files["strategy.json"])
                max_calls = gh_study.call_cap(files, meta["config"], native)
                iterations = gh_study.iteration_cap(native)
                if preset:
                    strategy = preset.get("strategy", {})
                    check(
                        preset.get("limit", max_calls) <= max_calls,
                        f"{quickstart.BUDGET_FILE} · limit 超过登记项目上限 {max_calls}",
                    )
                    check(
                        iterations is None
                        or strategy.get("iterations", iterations) <= iterations,
                        f"{quickstart.BUDGET_FILE} · strategy.iterations 超过登记项目上限 {iterations}",
                    )
                    check(
                        1 <= strategy.get("seconds", 1) <= 3600,
                        f"{quickstart.BUDGET_FILE} · strategy.seconds 须为 1–3600",
                    )
                result["nativeSearch"] = {
                    "developmentCount": native.SPEC["stages"][-1],
                    "strategy": settings["strategy"],
                    "limit": min(settings["limit"], max_calls),
                    "maxCalls": max_calls,
                    **({"maxIterations": iterations} if iterations else {}),
                    **(
                        {"objective": native.SPEC["objective"]}
                        if gh_study.distance(native)
                        else {}
                    ),
                    **({"algorithmMode": "full"} if gh_study.full(native) else {}),
                }
            if "reuse" in body:
                if native:
                    result["nativeSearch"].update(
                        limit=None, strategy=record["strategy"]
                    )
                draft.reused = deepcopy(meta | result)
            draft.imported = deepcopy(
                {
                    "config": meta["config"],
                    "draft": result["draft"],
                    "localBks": result["localBks"],
                    "fixedRules": result["fixedRules"],
                    "narrowed": "allowedTargets" in result,
                    "registered": bool(fixed_batch or numeric_seconds),
                }
            )
            return meta | result
        if path in ("plan", "selftest"):
            base = {"config", "snapshot", "trusted"}
            expected = base | (
                {"examples"} if path == "selftest" else {"limit", "strategy"}
            )
            optional = (
                {"approvedDependencies"}
                if path == "selftest"
                else {
                    "approvedDependencies",
                    "checkMode",
                    "examples",
                    "inlineConsent",
                    "bks",
                }
            )
            check(
                body.keys() - optional == expected
                and body["trusted"] is True
                and type(body.get("inlineConsent", False)) is bool,
                "请先检查并确认本地项目可信",
            )
            check(
                draft.snapshot and body["snapshot"] == draft.snapshot[0],
                "项目已变化，请重新导入",
            )
            files = draft.snapshot[1]
            binding_key = (
                (draft.session, body["snapshot"]) if draft.session else body["snapshot"]
            )
            config = body["config"]
            if path == "plan":
                default = draft.imported.get("localBks") if draft.imported else None
                if (
                    default
                    and isinstance(config, dict)
                    and any(
                        config.get(key) != draft.imported["config"].get(key)
                        for key in ("evaluator", "development")
                    )
                ):
                    default = None
                draft.local_reference = (
                    local_bks.choose(body["bks"], default) if "bks" in body else default
                )
            check(isinstance(config, dict) and config.keys() <= scope.FIELDS)
            scope.validate_definition_text(config)
            if draft.imported:
                config = frozen.validate_definition(draft.imported, config)
                if draft.imported["registered"]:
                    original = draft.imported["config"]
                    narrowed = draft.imported["narrowed"]
                    check(
                        frozen.same_execution(config, original, narrowed=narrowed),
                        "登记项目须保持原始执行入口、数据、评测器、方向和可改范围",
                    )
                    if narrowed:
                        scope.validate_narrowing(files, config, original)
            body = body | {"config": config}
            if draft.reused:
                body = frozen.validate(draft.reused, files, body)
            native = gh_study.registered(files, config)
            if (
                draft.imported
                and draft.imported["narrowed"]
                and not environment.fixed_seconds(files)
            ):
                check(gh_study.full(native), "GH1000 登记项目与原始执行规则不符")
            env = intake.dependency_info(files, config)
            check(not env["error"], env["error"])
            check(
                env["dependencies"] == body.get("approvedDependencies", []),
                "请核对并确认项目依赖",
            )
            if env["dependencies"] and not native:
                signature = environment.prepare(files)
                if "solverSeconds" in signature:
                    signature["solverSeconds"] = scope.solve_limit(
                        config, signature["solverSeconds"]
                    )
                config = config | {"environment": signature}
            if path == "selftest":
                check(
                    not native,
                    "此任务的业务检查由登记运行器执行，可在基线中查看逐例结果",
                )
                intake.validate_test(files, config)
                binding = self.selftests.binding(binding_key, config)
                return self.selftests.run(
                    files, config, binding, body["examples"], draft=draft.proofs
                )
            check(
                "examples" not in body or isinstance(body["examples"], list),
                "评测器自测须提供 JSON 数组",
            )
            examples_sha = self.selftests.examples_sha(
                files, config, body.get("examples")
            )
            started = monotonic()
            try:
                model_policy = routing.snapshot()
                replay_record = None
                if comparison is not None:
                    baseline, model_seed = comparison
                    model_policy = model_policy | {"seed": model_seed}
                    routing.validate(model_policy)
                    if baseline is not None:
                        config, replay_record = self._comparison_receipt(
                            files, config, baseline
                        )
                plan = search.prepare(
                    files,
                    config,
                    body["strategy"],
                    body["limit"],
                    replay_record=replay_record,
                    model_policy=model_policy,
                    contextual=True,
                    check_mode=feasibility.validate_mode(body.get("checkMode", "auto")),
                )
            except gh_native.RunnerUnavailable as exc:
                raise ValueError(str(exc)) from None
            except ImportError as exc:
                module = (
                    exc.name if exc.name and exc.name.isidentifier() else "项目依赖"
                )
                raise ValueError(
                    f"预检未通过 · 无法加载依赖 {module}，请检查 uv 环境"
                ) from None
            except ValueError as exc:
                raise ValueError(
                    preflight.project_error(files, body["config"], exc)
                ) from None
            binding = self.selftests.binding(binding_key, plan["config"])
            dedicated = bool(native) or timed.matches(files, plan["config"])
            gate, evidence = self.selftests.read(
                files,
                config,
                binding,
                examples_sha,
                dedicated=dedicated,
                draft=draft.proofs,
            )
            restriction = frozen.block_reason(files, plan["config"])
            if restriction:
                gate = {"blocked": True, "message": restriction, "status": "restricted"}
            if comparison is not None and gate["blocked"]:
                raise self.problem(409, gate["message"])
            plan["preflight"] = preflight.stamp(started)
            if "validation" in plan:
                plan["preflight"]["feasibility"] = plan["validation"]
            trusted = "benchmark" in plan["baseline"].get(
                "artifacts", {}
            ) and timed.matches(files, plan["config"])
            reuse = self.holdout_usage.count(plan["testHash"])
            ticket = None if restriction else uuid4().hex
            with self.app.guard:
                draft.pending = None if restriction else (ticket, files, plan)
                draft.pending_selftest = (
                    binding,
                    examples_sha,
                    gate,
                    evidence,
                    dedicated,
                    body.get("inlineConsent", False),
                )
            baseline = (
                _client_full_eval(plan["baseline"])
                if gh_study.full(native)
                else plan["baseline"]
            )
            return {
                "ticket": ticket,
                **(
                    {"config": plan["config"]}
                    if environment.long_task(plan["config"])
                    else {}
                ),
                "baseline": baseline,
                "localBks": draft.local_reference,
                "routePoints": insights.route_points(files, plan),
                "guardDefinitions": intake.guard_definitions(
                    files, plan["config"], native
                ),
                "provider": routing.provider_of(model_policy),
                "selftestGate": gate,
                **({"study": plan["study"]} if "study" in plan else {}),
                **{
                    k: plan[k]
                    for k in (
                        "promptPreview",
                        "qualityContext",
                        "researchPolicy",
                        "exchangePolicy",
                        "dispatchPolicy",
                        "business",
                        "controllerPolicy",
                        "candidateWorkers",
                        "solveSlots",
                    )
                    if k in plan
                },
                "developmentChecks": recheck.development(
                    files, config, plan["baseline"], []
                ),
                "holdoutReuse": reuse,
                "trustedBenchmark": trusted,
                "userRules": generated.identified(files)
                or supplement.identified(files, plan["config"]),
                "experiment": definition.contract(
                    files, plan["config"], plan["strategy"], plan["limit"], False
                ),
            } | {
                k: plan[k]
                for k in (
                    "token",
                    "preview",
                    "testHash",
                    "preflight",
                    "proposalContext",
                )
            }
        if path == "verify" and (
            body.keys() == {"id"}
            or (body.keys() == {"id", "scope"} and body["scope"] == "savedOutputs")
        ):
            folder = self.folder(body["id"])
            check(
                self.read_record(folder)["status"]
                in ("completed", "blocked", "stopped")
            )
            if "scope" in body:
                return search.verify(folder, saved_outputs=True)
            return search.verify(folder)
        raise self.problem(400, "请核对项目操作")

    @staticmethod
    def _comparison_receipt(files, config, baseline):
        # Replay does not apply the new-plan checks for scope, delivery, or the
        # live environment. Apply those checks before reusing historical evidence.
        config = {"searchGuards": {}} | config
        scope.validate(files, config)
        history.delivery_files(files, config)
        study = gh_study.registered(files, config)
        check(study is not None, "公平对照仅支持有基线回执的登记项目")
        check(type(baseline) is dict, "请提供登记原版的基线回执")
        if study is gh_b:
            check(
                baseline.get("baselineSource") == "official5s", "须提供 GH1000 原版基线"
            )
        search.check_environment(study)
        return config, {"baseline": deepcopy(baseline)}

    def start(self, body):
        if self.local.locked():
            raise self.problem(409, "本地评测尚未完成")
        draft = next(
            (
                d
                for d in self._drafts.values()
                if d.pending and d.pending[0] == body.get("ticket")
            ),
            None,
        )
        if not draft:
            raise self.problem(410, "计划失效，请重新预检")
        capacity = self.capacity()
        if capacity["otherActive"]:
            raise self.problem(409, "其他工作模式正在运行实验")
        if len(self.runs) >= capacity["limits"]["experiments"]:
            raise self.problem(409, "已达到并行实验上限，可在全局设置调整")
        self._last = draft
        ticket, files, plan = draft.pending
        expected = {"ticket": ticket, "confirm": plan["token"], "consent": True}
        # The preflight ticket determines the consent protocol. A caller cannot
        # drop a field during start to downgrade an inline ticket to the old API.
        binding, examples_sha, planned_gate, evidence, dedicated, inline = (
            draft.pending_selftest
        )
        if inline:
            provider = routing.provider_of(plan["modelPolicy"])
            check(
                body.get("confirmProvider")
                == provider
                == settings.configured_provider(),
                "供应商已变化，请重新预检并授权",
            )
            expected.update(confirmProvider=provider)
        if inline or plan["strategy"].get("qualitySearch"):
            check(
                bool(plan.get("promptPreview", "").strip()), "缺少发送预览，请重新预检"
            )
        if plan["limit"] > 4:
            check(type(body.get("confirmLimit")) is int, "请再次确认调用上限")
            expected.update(confirmLimit=plan["limit"])
        check(body == expected and body["consent"] is True, "请核对授权和计划")
        if planned_gate["blocked"]:
            raise self.problem(409, planned_gate["message"])
        config = plan["config"]
        with self.selftests.locked(files, config, dedicated=dedicated):
            gate, latest = self.selftests.read(
                files,
                config,
                binding,
                examples_sha,
                dedicated=dedicated,
                draft=draft.proofs,
            )
            if gate["blocked"]:
                raise self.problem(409, gate["message"])
            if latest != evidence:
                raise self.problem(409, "评测器自测结果已变化，请重新预检")
            key = uuid4().hex
            check(not self.root.is_symlink())
            self.root.mkdir(exist_ok=True, mode=0o700)
            folder = self.root / key
            local_bks.store(self.app.data, key, draft.local_reference)
            record = search.begin(folder, files, plan)
        draft.pending_selftest = None
        draft.pending = None
        thread = Thread(target=self.execute, args=(folder, files, record), daemon=False)
        self.runs[key] = _Run(thread)
        self.active = next(iter(self.runs))
        self.worker = thread
        try:
            thread.start()
        except RuntimeError:
            self.runs.pop(key)
            self.active = next(iter(self.runs), None)
            raise
        return {"id": key}

    def execute(self, folder, files, record):
        job = self.runs[record["id"]]

        def admit(event):
            with self.app.guard:
                if job.stopped:
                    return False
                event["at"] = now()
                return True

        def finish():
            with self.app.guard:
                job.accepting = False
                return job.stopped

        try:
            agents = {
                name: settings.client(record["mode"], name, codex=codex)
                for name in record["modelPolicy"]["weights"]
            }
            trial = search.Trial(folder, files, record, agents)
            trial.resource_root = self.app.data / "concurrency"
            asyncio.run(trial.run(admit, finish))
        except (
            asyncio.CancelledError,
            ValueError,
            TypeError,
            KeyError,
            OSError,
            RuntimeError,
            subprocess.SubprocessError,
            ArithmeticError,
            AssertionError,
        ) as error:
            finish()
            logging.getLogger(__name__).error(
                "Project experiment interrupted: %s", type(error).__name__
            )
            last = record["events"][-1] if record["events"] else {}
            if last.get("verdict") == "interrupted":
                record["elapsed"] = last["elapsed"]
            record.update(
                status="interrupted",
                reason=(
                    "uv 项目环境不可用，请检查依赖缓存并重新预检"
                    if "environment" in record["config"] and not record["events"]
                    else last["reason"]
                    if last.get("verdict") == "interrupted"
                    else str(error)
                    if isinstance(error, gh_native.RunnerUnavailable)
                    else "调度中断，请检查本机环境与已保存版本"
                ),
                selected="P00",
                stopReason="engine_error",
                completedAt=now(),
            )
            history.store(folder, record)
        finally:
            with self.app.guard:
                self.runs.pop(record["id"])
                self.active = next(iter(self.runs), None)
