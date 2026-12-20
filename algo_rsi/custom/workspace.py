"""Local uploads. A confirmed ticket can start at most one Codex search."""

import re
import subprocess
from contextlib import suppress
from copy import deepcopy
from pathlib import Path
from threading import Event, Lock, Thread
from time import monotonic
from uuid import uuid4

from algo_rsi import definition, holdout_reuse, insights, preflight
from algo_rsi.engine import BLOCKING_ERRORS
from algo_rsi.experiment.records import now
from algo_rsi.experiment.records import save as atomic_save

from . import runtime
from .audit import (
    ARCHIVE,
    STOP_MESSAGES,
    commit,
    create,
    difference,
    load,
    messages_for,
    persist_detail,
    report,
    save,
    search_status,
    supplement,
    verify,
)
from .engine import ATTEMPTS_POLICY, SEARCH_POLICY, complete, evolve

EXAMPLES = Path(__file__).resolve().parents[2] / "docs/final-demo/examples"
INTERRUPTED = (
    "本地实验中断。请核对版本存储、可用磁盘空间及评测环境。已保留现有记录，未自动重试。"
)


def samples():
    def text(file):
        return (EXAMPLES / file).read_text()

    sample = {
        "description": "每个 case 含整数字段 a、b、c，正整数权重 wa、wb、wc 和整数边界 lo、hi。"
        "返回一个满足 lo ≤ x ≤ hi 的整数 x，尽量靠近权重更大的位置。",
        "goal": "最小化所有实例的 wa*abs(x-a) + wb*abs(x-b) + wc*abs(x-c) 之和。",
        "algorithm": text("algorithm.py"),
        "evaluator": text("evaluator.py"),
        "direction": "min",
        "limit": 2,
        "policy": ATTEMPTS_POLICY,
        "format": "csv",
        "text": text("data.csv"),
        "testText": text("test.csv"),
        "testFormat": "csv",
    }
    return {"sample": sample, "sampleJson": text("data.json"), "rules": runtime.RULES}


class Uploads:
    def __init__(self, app, problem):
        self.app = app
        self.problem = problem
        self.root = app.data / "uploads"
        self.active = None
        self.pending = None
        self.worker = None
        self.stopping = Event()
        self.accepting_stop = False
        self.stop_requested_at = None
        self.local = Lock()
        self._summaries = {}
        self.holdout_usage = holdout_reuse.Usage(
            (self.root,),
            "upload",
            lambda path: holdout_reuse.upload_review(load(path.parent, pick="")),
            extras=((ARCHIVE / "independent.json", self._archive_holdout),),
        )

    @staticmethod
    def _archive_holdout(_path):
        evidence = supplement()
        return holdout_reuse.upload_review(
            evidence | {"generalization": evidence.get("assessment")}
        )

    def folder(self, key):
        return (
            ARCHIVE
            if key == "7c0af52c65974fa2b832e029489eb43a"
            and not (self.root / key).exists()
            else self.root / key
        )

    def _read(self, key, *, pick=None):
        if not isinstance(key, str) or not re.fullmatch("[0-9a-f]{32}", key):
            raise self.problem(404, "没有这份上传实验")
        folder = self.folder(key)
        if folder.is_symlink() or not (folder / "record.json").is_file():
            raise self.problem(404, "没有这份上传实验")
        item = load(folder, pick=pick)
        if folder == ARCHIVE:
            item["supplement"] = supplement()
        if item["id"] != key:
            raise self.problem(409, "记录标识不匹配")
        if item["status"] == "running" and self.active != key:
            item.update(status="interrupted", reason=INTERRUPTED)
        item["stopRequested"] = key == self.active and self.stopping.is_set()
        return item

    def _summary(self, folder):
        path = folder / "record.json"
        if folder.is_symlink() or path.is_symlink():
            raise ValueError("invalid_folder")
        stat = path.stat()
        revision = f"{stat.st_ino}-{stat.st_mtime_ns}-{stat.st_size}-{self.active == folder.name}"
        cached = self._summaries.get(folder.name)
        if cached is not None and cached["revision"] == revision:
            return cached.copy()
        item = self._read(folder.name, pick="")
        summary = {
            "id": item["id"],
            "createdAt": item["createdAt"],
            "mode": item.get("mode", "codex"),
            "status": item["status"],
            "goal": item["inputs"]["goal"],
            "revision": revision,
            "baselineOnly": not item["events"] and item["status"] == "completed",
        }
        self._summaries[folder.name] = summary
        return summary.copy()

    def read(self, path, query):
        with self.app.guard:
            if path == "/api/custom/state":
                rows = []
                if (ARCHIVE / "record.json").is_file():
                    original = load(ARCHIVE)
                    if self.folder(original["id"]) == ARCHIVE:
                        rows.append(
                            {
                                "id": original["id"],
                                "goal": "真实回放 · 加权绝对偏差",
                                "createdAt": original["createdAt"],
                                "status": "completed",
                            }
                        )
                if self.root.is_dir():
                    for folder in self.root.iterdir():
                        if not re.fullmatch("[0-9a-f]{32}", folder.name):
                            continue
                        try:
                            rows.append(self._summary(folder))
                        except (OSError, KeyError, ValueError, TypeError, self.problem):
                            rows.append(
                                {
                                    "id": folder.name,
                                    "createdAt": "",
                                    "status": "broken",
                                    "goal": "记录不完整",
                                }
                            )
                return dict(
                    active=self.active,
                    records=sorted(rows, key=lambda r: r["createdAt"], reverse=True),
                    **samples(),
                )
            if (
                path == "/api/custom/run"
                and query.keys() in ({"id"}, {"id", "pick"})
                and len(query["id"]) == 1
            ):
                pick = query.get("pick", [None])
                if len(pick) != 1 or (
                    pick[0] is not None
                    and not re.fullmatch("latest|P[0-9]{2,4}", pick[0])
                ):
                    raise self.problem(400, "候选编号无效")
                record = self._read(query["id"][0], pick=pick[0])
                proof = record.get("preflight", {}).get("feasibility")
                if "checkMode" not in record["inputs"] or proof != record[
                    "baseline"
                ].get("artifacts", {}).get("feasibility"):
                    record.get("preflight", {}).pop("feasibility", None)
                insights.annotate(record, self.folder(record["id"]), project=False)
                view = definition.upload_contract(record["inputs"])
                return record | {"experiment": view, "userRules": bool(view["checker"])}
        raise self.problem(404, "未知上传操作")

    def write(self, path, body):
        with self.app.guard:
            if self.app.closing:
                raise self.problem(503, "工作台正在关闭")
            if path == "/api/custom/start":
                return self._start(body)
            if path == "/api/custom/stop" and body.keys() == {"id"}:
                if self.active != body["id"] or not self.accepting_stop:
                    raise self.problem(409, "当前实验已结束提案阶段")
                if not self.stopping.is_set():
                    self.stop_requested_at = now()
                self.stopping.set()
                return {"ok": True}
            if path == "/api/custom/plan":
                self.pending = None
            elif path == "/api/custom/verify" and body.keys() == {"id"}:
                record = self._read(body["id"], pick="")
                if record["status"] == "interrupted":
                    raise self.problem(409, "实验中断，已有记录可查看，完整复算不可用")
                if record["status"] == "running":
                    raise self.problem(409, "请选已结束的实验")
            else:
                raise self.problem(400, "请检查提交的字段")
            if not self.local.acquire(blocking=False):
                raise self.problem(409, "本地评测尚未完成")
        try:
            if path == "/api/custom/verify":
                return verify(self.folder(body["id"]))
            started = monotonic()
            item = create(
                {"checkMode": "auto"} | deepcopy(body), uuid4().hex, contextual=True
            )
            item["preflight"] = preflight.stamp(started) | {
                "feasibility": item["baseline"]["artifacts"]["feasibility"]
            }
            reuse = self.holdout_usage.count(item["testSha256"])
            ticket = uuid4().hex
            with self.app.guard:
                self.pending = (ticket, item)
            view = definition.upload_contract(item["inputs"])
            return dict(
                experiment=view,
                provider=item["mode"],
                userRules=bool(view["checker"]),
                ticket=ticket,
                holdoutReuse=reuse,
                **{
                    k: item[k]
                    for k in (
                        "token",
                        "proposalContext",
                        "baseline",
                        "preflight",
                        "count",
                        "datasetSha256",
                        "testCount",
                        "testSha256",
                    )
                },
            )
        except ValueError as exc:
            if path == "/api/custom/plan":
                raise self.problem(
                    400, preflight.upload_error(body, exc)[:300]
                ) from None
            raise self.problem(409, "记录与本地复算不一致") from None
        finally:
            self.local.release()

    def _start(self, body):
        if (
            self.app.active
            or self.active
            or self.app.projects.active
            or not self.pending
        ):
            raise self.problem(409, "已有实验运行或方案已失效")
        ticket, item = self.pending
        expected = {
            "ticket": ticket,
            "confirm": item["token"],
            "consent": True,
        }
        inputs = item["inputs"]
        if inputs["limit"] > 4:
            if type(body.get("confirmLimit")) is not int:
                raise self.problem(409, "请再次确认本次模型调用上限")
            expected["confirmLimit"] = inputs["limit"]
        if body.get("consent") is not True or body != expected:
            raise self.problem(409, "请核对方案并授权本次模型提案")
        key = item["id"]
        folder = self.root / key
        self.root.mkdir(mode=0o700, exist_ok=True)
        if self.root.is_symlink():
            raise self.problem(409, "实验存储路径无效")
        folder.mkdir(mode=0o700)
        item["confirmedAt"] = now()
        if "confirmLimit" in expected:
            item["confirmedLimit"] = expected["confirmLimit"]
        save(folder, item)
        self.pending = None
        self.stopping.clear()
        self.stop_requested_at = None
        self.accepting_stop = True
        self.active = key
        self.worker = Thread(target=self._execute, args=(folder, item), daemon=False)
        self.worker.start()
        return {"id": key}

    def _execute(self, folder, item):
        inputs = item["inputs"]
        search = inputs.get("policy") == SEARCH_POLICY
        messages = messages_for(item["mode"], search)
        sources = {"P00": inputs["algorithm"]}
        refs = {}

        def on_stop(reason, elapsed):
            item.update(stopReason=reason, elapsed=elapsed)

        def emit(event):
            event = deepcopy(event)
            if event["phase"] == "started":
                # Admit the attempt under the same lock that accepts /stop.
                # The worker only receives a grant after admission succeeds.
                with self.app.guard:
                    if self.stopping.is_set():
                        return False
                    event["at"] = now()
                    item["events"].append(event)
            else:
                event["at"] = now()
                event["reason"] = messages.get(event["verdict"], "本轮无有效提案")
                event["diff"] = ""
                # Persist the receipt before attempting any Git writes.
                item["events"].append(event)
                save(folder, item)
                if (
                    event["verdict"] == "engine_error"
                    or not isinstance(event.get("receipt"), dict)
                    or (search and not {"island", "elites", "elapsed"} <= event.keys())
                ):
                    raise ValueError("incomplete_attempt")
                if event.get("source"):
                    ref = refs[event["parent"]]
                    sha = commit(folder, event["id"], event["source"], ref)
                    event.update(sha=sha, diff=difference(folder, ref, sha))
                    sources[event["id"]] = event["source"]
                    refs[event["id"]] = sha
                item.update(best=event["best"], bestSource=sources[event["best"]])
                if search and "elites" in event:
                    item.update(elites=event["elites"], elapsed=event["elapsed"])
                    item["events"][-1] = persist_detail(folder, event)
            save(folder, item)

        def finalize():
            item["completedAt"] = now()
            atomic_save(folder / "best.py", item["bestSource"].encode())
            atomic_save(folder / "selected.py", item["selectedSource"].encode())
            save(folder, item)

        try:
            item["base"] = refs["P00"] = commit(folder, "P00", inputs["algorithm"])
            save(folder, item)
            cases = runtime.parse_data(inputs["format"], inputs["text"])
            options = (
                {"strategy": inputs["strategy"], "on_stop": on_stop} if search else {}
            )
            source = evolve(
                **{
                    k: inputs[k]
                    for k in (
                        "algorithm",
                        "evaluator",
                        "direction",
                        "description",
                        "goal",
                        "limit",
                    )
                },
                policy=inputs.get("policy"),
                model_policy=item["modelPolicy"],
                read_only=item.get("proposalContext"),
                cases=cases,
                baseline=item["baseline"],
                emit=emit,
                stop=self.stopping.is_set,
                **options,
            )
            with self.app.guard:
                self.accepting_stop = False
                requested = self.stop_requested_at
                if search:
                    item["decisionAt"] = now()
                    if requested is not None:
                        item["stopRequestedAt"] = requested
            if source != item["bestSource"] or len(item["events"]) % 2:
                raise ValueError("selection mismatch")
            valid = sum(
                bool((e.get("evaluation") or {}).get("valid")) for e in item["events"]
            )
            last = item["events"][-1] if item["events"] else {}
            if search:
                stop_reason = item["stopReason"]
                if requested is not None and stop_reason not in BLOCKING_ERRORS:
                    item["stopReason"] = stop_reason = "manual"
                if stop_reason == "manual" and requested is None:
                    raise ValueError("missing_stop_request")
                status = search_status(stop_reason)
                stop_message = STOP_MESSAGES.get(stop_reason) or messages[stop_reason]
                item.update(status=status, reason=stop_message)
            elif last.get("verdict") in BLOCKING_ERRORS:
                item.update(status="blocked", reason=last["reason"])
            elif requested is not None:
                item.update(
                    status="stopped", reason="已停止，保留已完成评测中的最佳版本"
                )
            elif not complete(
                inputs.get("policy"), inputs["limit"], len(item["events"]) // 2, valid
            ):
                item.update(
                    status="blocked", reason=last.get("reason", "未取得有效候选")
                )
            else:
                item["status"] = "completed"
            if item["status"] == "completed":
                reason = (
                    "无严格改善，保留初始算法"
                    if item["best"] == "P00"
                    else "保留上传数据上得分最佳的算法"
                )
                if valid == 1:
                    reason = "仅有一份有效候选，未启封独立测试。" + reason
                if valid >= 2 and item["best"] != "P00" and item["testCount"]:
                    item.update(
                        frozen=item["best"],
                        frozenAt=now(),
                        status="running",
                        reason="已冻结开发最佳，正在独立复评",
                    )
                    save(folder, item)
                    outcome = report(inputs, source)
                    item["generalization"] = outcome
                    if outcome["passed"]:
                        item.update(selected=item["best"], selectedSource=source)
                        reason = "独立测试无退化且总分改善，推荐冻结版本"
                    else:
                        reason = "独立测试未通过，保留初始算法"
                if search:
                    reason = stop_message + "。" + reason
                item.update(status="completed", reason=reason)
            finalize()
        except (
            ValueError,
            TypeError,
            KeyError,
            OSError,
            RuntimeError,
            subprocess.SubprocessError,
        ):
            # Never copy exception text, file paths or process output to the browser.
            with self.app.guard:
                self.accepting_stop = False
            item.update(
                status="interrupted",
                reason=INTERRUPTED,
                selected="P00",
                selectedSource=inputs["algorithm"],
            )
            if search:
                item["stopReason"] = "engine_error"
            # If storage stays unavailable, the preceding atomic checkpoint
            # remains readable and is shown as interrupted when its worker exits.
            with suppress(OSError):
                atomic_save(folder / "selected.py", inputs["algorithm"].encode())
            with suppress(OSError):
                item["completedAt"] = now()
                save(folder, item)
        finally:
            with self.app.guard:
                self.accepting_stop = False
                self.active = None
