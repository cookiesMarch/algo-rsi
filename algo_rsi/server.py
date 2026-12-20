"""Single-user loopback server. Browser inputs never choose filesystem paths."""

import argparse
import fcntl
import json
import mimetypes
import os
import re
import signal
import stat
import subprocess
import tempfile
from collections.abc import Iterator
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Lock, Thread
from urllib.parse import parse_qs, urlsplit
from uuid import uuid4

from algo_rsi import concurrency, datasets, experiment
from algo_rsi.assistant import Assistant
from algo_rsi.custom.strategy import BOUNDS, PRESETS
from algo_rsi.custom.workspace import Uploads
from algo_rsi.delivery import Trials
from algo_rsi.experiment.records import encode, save
from algo_rsi.limits import MAX_ATTEMPTS, MAX_SEARCH_CALLS, MAX_SOURCE_BYTES
from algo_rsi.problems import catalog, parse_dataset
from algo_rsi.projects.workspace import Projects

LIMITS = {"attempts": MAX_ATTEMPTS, "sourceBytes": MAX_SOURCE_BYTES}
ASSETS = {
    "projects.html",
    "projects.css",
    "projects.js",
    "frozen-source.js",
    "project-guide.md",
    "intake.js",
    "selftest.js",
    "project-views.js",
    "gh-results.js",
    "research.js",
    "lineage.js",
    "preflight.js",
    "exploration.js",
    "exploration.css",
    "gallery.js",
    "gallery.css",
    "guards.css",
    "assistant.js",
    "assistant.css",
    "workbench.js",
    "strategy.js",
    "workbench.css",
    "index.html",
    "custom.html",
    "custom.js",
    "custom-results.js",
    "curve.js",
    "custom.css",
    "app.js",
    "protocol.js",
    "vrptw.js",
    "scenarios.js",
    "scheduling.js",
    "style.css",
    "views.js",
    "agent.js",
    "ui.js",
}
WEB = Path(__file__).resolve().parents[1] / "web"


def summary(folder: Path) -> dict:
    record = json.loads((folder / "experiment.json").read_bytes())
    if record["mode"] not in ("codex", "fixture") or not isinstance(
        record["runId"], str
    ):
        raise ValueError("invalid_experiment")
    return {
        "mode": record["mode"],
        "runId": record["runId"],
        "createdAt": record.get("createdAt"),
        "scenario": record.get("plan", {}).get("scenario"),
    }


class Problem(Exception):
    def __init__(self, status: int, text: str) -> None:
        super().__init__(text)
        self.status = status


def uploaded_cases(spec: dict, upload: object) -> list[dict]:
    if (
        not isinstance(upload, dict)
        or upload.keys() != {"format", "text"}
        or not isinstance(upload["text"], str)
        or not isinstance(upload["format"], str)
    ):
        raise Problem(400, "请直接上传登记格式的文本文件")
    if len(upload["text"].encode("utf-8")) > 65536:
        raise Problem(400, "输入文件上限为 64 KiB")
    if upload["format"] not in spec.get("datasetFormats", ()):
        raise Problem(400, "所选项目不支持此输入格式")
    try:
        return parse_dataset(spec["id"], upload["format"], upload["text"])
    except ValueError as error:
        raise Problem(400, "输入数据错误，" + str(error)) from error


class Workspace:
    def __init__(self, root: Path, data: Path, replay: Path | None, roots=()) -> None:
        self.root = root.resolve()
        self.data = data.resolve()
        if self.data.is_relative_to(self.root):
            raise ValueError("实验目录须在项目外")
        self.data.mkdir(mode=0o700, parents=True, exist_ok=True)
        self.replay = replay.resolve() if replay else None
        self.guard = Lock()
        self.uploads = Uploads(self, Problem)
        self.projects = Projects(self, Problem, roots)
        self.assistant = Assistant(self, Problem)
        self.verifying = False
        self.closing = False
        self.worker: Thread | None = None
        self.pending: tuple[str, dict] | None = None
        self.active: str | None = None
        self.errors: dict[str, str] = {}

    def folders(self) -> dict[str, Path]:
        result = {}
        if self.replay:
            result["demo"] = self.replay
        for folder in self.data.iterdir():
            if (
                re.fullmatch("[0-9a-f]{32}", folder.name)
                and not folder.is_symlink()
                and folder != self.replay
                and (folder / "experiment.json").is_file()
            ):
                result[folder.name] = folder
        return result

    def catalog_entries(self, *, strict=False):
        # Display metadata must never block the original journals or enter a draft.
        try:
            flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
            fd = os.open(self.data / "catalog.json", flags)
            with os.fdopen(fd, "rb") as file:
                info = os.fstat(file.fileno())
                if not stat.S_ISREG(info.st_mode) or info.st_size > 4 * 1024 * 1024:
                    raise ValueError
                data = json.load(file)
            if not isinstance(data, dict) or not all(
                isinstance(v, dict)
                and v.keys() <= {"title", "removed", "purged", "featured"}
                and isinstance(v.get("title", ""), str)
                and isinstance(v.get("removed", False), bool)
                and isinstance(v.get("featured", False), bool)
                and isinstance(v.get("purged", False), bool)
                and (not v.get("purged") or v.get("removed"))
                for v in data.values()
            ):
                raise ValueError
            return data
        except FileNotFoundError:
            return {}
        except (OSError, ValueError, RecursionError):
            if strict:
                raise Problem(409, "请检查本机目录设置") from None
            return {}

    def manage_catalog(self, body):
        action = body.get("action")
        fields = {"key", "action"} | ({"title"} if action == "rename" else set())
        if body.keys() != fields or action not in (
            "rename",
            "delete",
            "restore",
            "purge",
            "feature",
            "unfeature",
        ):
            raise Problem(400, "请检查管理操作")
        key = body["key"]
        if not isinstance(key, str) or ":" not in key:
            raise Problem(400, "请检查记录编号")
        kind, ident = key.split(":", 1)
        if kind == "example":
            found = any(s["demo"] and s["id"] == ident for s in self.projects.sources)
        elif kind == "project":
            found = any(r["id"] == ident for r in self.projects.summaries())
        elif kind == "upload":
            rows = self.uploads.read("/api/custom/state", {})["records"]
            found = any(r["id"] == ident for r in rows)
        else:
            found = kind == "legacy" and ident != "demo" and ident in self.folders()
        if not found:
            raise Problem(404, "没有这条记录")
        with self.guard:
            active = {
                "project": self.projects.active,
                "upload": self.uploads.active,
                "legacy": self.active,
            }
            if action in ("delete", "purge") and (
                self.projects.is_active(ident)
                if kind == "project"
                else ident == active.get(kind)
            ):
                raise Problem(409, "实验运行中，结束后才能删除")
            data = self.catalog_entries(strict=True)
            item = data.setdefault(key, {})
            if item.get("purged"):
                raise Problem(409, "该项已从列表彻底删除")
            if action in ("feature", "unfeature"):
                if (
                    kind != "project"
                    or item.get("removed")
                    or self.projects.is_active(ident)
                    or not self.projects.can_feature(ident)
                ):
                    raise Problem(409, "仅可选择已完成且原始材料完整的实验")
                item["featured"] = action == "feature"
            elif action == "rename":
                title = body["title"]
                if (
                    not isinstance(title, str)
                    or not title.isprintable()
                    or not 1 <= len(title.strip()) <= 120
                ):
                    raise Problem(400, "请输入 1 至 120 个可显示字符")
                item["title"] = title.strip()
            elif action == "delete":
                item["removed"] = True
            elif action == "purge":
                if not item.get("removed"):
                    raise Problem(409, "只能彻底删除已删除列表中的项目")
                # Keep a tombstone so discovery cannot re-add the item.
                data[key] = {"removed": True, "purged": True}
            else:
                item.pop("removed", None)
            if not item:
                del data[key]
            if len(encode(data)) > 4 * 1024 * 1024:
                raise Problem(409, "本机目录设置已满")
            save(self.data / "catalog.json", data)
            return {"ok": True}

    def read(self, path: str, query: dict[str, list[str]]) -> dict:
        if path == "/api/concurrency" and not query:
            with self.guard:
                return self.projects.capacity()
        if path.startswith("/api/projects/"):
            result = self.projects.read(path.removeprefix("/api/projects/"), query)
            if path == "/api/projects/state":
                return result | {"catalog": self.catalog_entries()}
            if path == "/api/projects/run":
                label = (
                    self.catalog_entries()
                    .get("project:" + result["id"], {})
                    .get("title")
                )
                if label:
                    return result | {"displayTitle": label}
            return result
        if path.startswith("/api/custom/"):
            result = self.uploads.read(path, query)
            if path == "/api/custom/state":
                result["otherActive"] = self.active or self.projects.active
                result["catalog"] = self.catalog_entries()
                result["projectSources"] = self.projects.sources
                result["projectRecords"] = self.projects.summaries()
                result["limits"] = LIMITS
                result["search"] = {
                    "maxCalls": MAX_SEARCH_CALLS,
                    "bounds": BOUNDS,
                    "presets": PRESETS,
                }
            return result
        with self.guard:
            folders = self.folders()
            if path == "/api/state":
                history, errors = {}, self.errors.copy()
                for key, folder in folders.items():
                    try:
                        history[key] = summary(folder)
                    except (OSError, KeyError, ValueError, TypeError, AttributeError):
                        errors[key] = "无法读取实验记录，请检查 experiment.json"
                return {
                    "records": list(history),
                    "history": history,
                    "projects": catalog(),
                    "limits": LIMITS,
                    "active": self.active,
                    "otherActive": self.uploads.active or self.projects.active,
                    "errors": errors,
                }
            if path == "/api/run" and set(query) == {"id"}:
                (key,) = query["id"]
                if key in folders:
                    state = experiment.snapshot(folders[key])
                    state.update(
                        readOnly=key == "demo",
                        stopRequested=(folders[key] / "stop").exists(),
                    )
                    if (
                        not state["readOnly"]
                        and not state["review"]
                        and state["status"] == "eligible"
                        and state["experiment"]["mode"] == "codex"
                    ):
                        try:
                            Trials(
                                self.root,
                                state["decision"]["base"],
                                scenario=state["experiment"]["plan"]["scenario"],
                            ).check()
                        except (ValueError, OSError, subprocess.SubprocessError):
                            state["reviewBlocked"] = (
                                "当前基线或工作区已变化，或无法核验。请在原基线的干净工作区评审。"
                            )
                    return state
            raise Problem(404, "没有这份记录")

    def write(self, path: str, body: dict) -> dict:
        if path == "/api/concurrency":
            with self.guard:
                if self.closing:
                    raise Problem(503, "工作台正在关闭")
                try:
                    concurrency.update(self.data / "concurrency", body)
                except ValueError as exc:
                    raise Problem(400, str(exc)) from exc
                return self.projects.capacity()
        if path == "/api/catalog":
            return self.manage_catalog(body)
        if path == "/api/datasets/split":
            if (
                body.keys() != {"format", "text", "count", "upload"}
                or type(body["upload"]) is not bool
            ):
                raise Problem(400, "请检查数据格式和留出数量")
            try:
                return datasets.split(
                    body["format"], body["text"], body["count"], upload=body["upload"]
                )
            except ValueError as exc:
                raise Problem(400, str(exc)[:160]) from None
        if path.startswith("/api/assistant/"):
            return self.assistant.write(path.removeprefix("/api/assistant/"), body)
        if path.startswith("/api/projects/"):
            return self.projects.write(path.removeprefix("/api/projects/"), body)
        if path.startswith("/api/custom/"):
            return self.uploads.write(path, body)
        with self.guard:
            if self.closing:
                raise Problem(503, "工作台正在关闭")
            if path in ("/api/project", "/api/plan"):
                self.pending = None
                scenario = body.get("scenario")
                spec = next((p for p in catalog() if p["id"] == scenario), None)
                if not spec:
                    raise Problem(400, "请选择已登记的本地项目")
                if path == "/api/project":
                    if body.keys() != {"scenario"}:
                        raise Problem(400, "只允许读取登记项目绑定的代码与评测器")
                    return experiment.prepare(
                        self.root, spec["goal"], scenario=scenario
                    )["project"]
                if (
                    body.keys() - {"dataset", "policy"}
                    != {
                        "goal",
                        "mode",
                        "checkProbe",
                        "limit",
                        "scenario",
                        "description",
                    }
                    or (
                        "policy" in body
                        and (body["mode"] != "codex" or body["policy"] != "attempts")
                    )
                    or not isinstance(body["goal"], str)
                    or len(body["goal"]) > 160
                ):
                    raise Problem(400, "请核对实验参数")
                if (
                    not isinstance(body["description"], str)
                    or not body["description"].strip()
                    or len(body["description"]) > 1000
                ):
                    raise Problem(400, "请填写问题描述，最多 1000 字")
                dataset = (
                    uploaded_cases(spec, body["dataset"]) if "dataset" in body else None
                )
                draft = experiment.prepare(
                    self.root,
                    body["goal"],
                    scenario=scenario,
                    description=body["description"],
                    dataset=dataset,
                    mode=body["mode"],
                    limit=body["limit"],
                    **({"policy": body["policy"]} if "policy" in body else {}),
                    check_depot=body["checkProbe"],
                )
                ticket = uuid4().hex
                if draft["plan"]["valid"]:
                    self.pending = ticket, draft
                return dict(draft, ticket=ticket)
            if path == "/api/start":
                return self.start(body)
            key = body.get("id")
            folders = self.folders()
            if not isinstance(key, str) or key not in folders:
                raise Problem(404, "没有这份记录")
            folder = folders[key]
            if key == "demo" and path != "/api/verify":
                raise Problem(409, "外部回放只读")
            if path in ("/api/suggest", "/api/stop"):
                if key != self.active:
                    raise Problem(409, "当前实验没有运行")
                if path == "/api/suggest" and body.keys() == {"id", "text"}:
                    experiment.suggest(folder, body["text"])
                elif path == "/api/stop" and body.keys() == {"id"}:
                    experiment.stop(folder)
                else:
                    raise Problem(400, "无效操作")
                return {"ok": True}
            if path == "/api/verify" and body.keys() == {"id"} and key != self.active:
                if not (folder / "decision.json").is_file():
                    raise Problem(409, "请等实验产生最终裁决")
                if self.verifying:
                    raise Problem(409, "请等当前复算完成")
                self.verifying = True
            elif (
                self.active
                or self.verifying
                or self.uploads.active
                or self.projects.active
            ):
                raise Problem(409, "请等正在运行的实验或复算完成")
            elif path == "/api/review" and body.keys() == {"id", "confirm"}:
                if summary(folder)["mode"] != "codex":
                    raise Problem(409, "工程样例不开放评审分支")
                return experiment.review(self.root, folder, confirm=body["confirm"])
            else:
                raise Problem(404, "未知操作")

        # The package is sealed. Do not hold up the live run's stop or suggestion.
        try:
            verified = experiment.verify(self.root, folder)
            return {"verified": True, "runId": verified["experiment"]["runId"]}
        finally:
            with self.guard:
                self.verifying = False

    def start(self, body: dict) -> dict:
        if (
            self.active
            or self.uploads.active
            or self.projects.active
            or not self.pending
        ):
            raise Problem(409, "实验已启动或方案失效，请核对实验记录")
        ticket, draft = self.pending
        expected = {"ticket": ticket, "confirm": draft["token"]}
        if draft["limit"] > 4:
            if type(body.get("confirmLimit")) is not int:
                raise Problem(409, "请再次确认调用上限")
            expected["confirmLimit"] = draft["limit"]
        if body != expected:
            raise Problem(409, "方案发生变化，请重新生成并确认")
        key = uuid4().hex
        self.active = key
        self.pending = None
        worker = Thread(target=self.execute, args=(key, draft), daemon=False)
        worker.start()
        self.worker = worker
        return {"id": key}

    def close(self) -> None:
        # Late HTTP handlers cannot start a new writer while the directory drains.
        with self.guard:
            self.closing = True
            worker = self.worker
            projects = list(self.projects.runs.values())
        if worker:
            worker.join()
        if self.uploads.worker:
            self.uploads.worker.join()
        for project in projects:
            project.thread.join()

    def execute(self, key: str, draft: dict) -> None:
        try:
            experiment.run(self.root, self.data / key, draft, confirm=draft["token"])
        except (OSError, ValueError, RuntimeError, subprocess.SubprocessError):
            with self.guard:
                self.errors[key] = (
                    "执行失败，请核对项目是否干净、基线版本与本机运行权限"
                )
        finally:
            with self.guard:
                self.active = None


class Handler(BaseHTTPRequestHandler):
    def respond(
        self, status: int, value: bytes | dict, mime: str = "application/json"
    ) -> None:
        data = (
            value
            if isinstance(value, bytes)
            else json.dumps(value, ensure_ascii=False, allow_nan=False).encode()
        )
        self.send_response(status)
        self.send_header("Content-Type", mime + "; charset=utf-8")
        if mime == "application/zip":
            self.send_header(
                "Content-Disposition", 'attachment; filename="algorithm-project.zip"'
            )
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Cross-Origin-Resource-Policy", "same-origin")
        self.send_header(
            "Content-Security-Policy",
            "default-src 'self'; frame-ancestors 'none'; base-uri 'none'; "
            "form-action 'none'; object-src 'none'",
        )
        self.end_headers()
        self.wfile.write(data)

    def dispatch(self) -> None:
        host = self.headers.get("Host")
        if host not in {
            f"{h}:{self.server.server_port}" for h in ("127.0.0.1", "localhost")
        }:
            raise Problem(403, "仅限本机访问")
        app = self.server.workspace
        url = urlsplit(self.path)
        if self.command == "GET":
            if url.path == "/favicon.ico":
                return self.respond(204, b"", "image/x-icon")
            query = parse_qs(url.query)
            # Keep bookmarked runs and project links, without a second gallery.
            legacy = "record" in query or "project" in query
            asset = {
                "/": "custom.html",
                "/examples": "index.html" if legacy else "projects.html",
                "/index.html": "index.html" if legacy else "projects.html",
                "/projects": "projects.html",
            }.get(url.path, url.path.removeprefix("/"))
            if asset in ASSETS:
                return self.respond(
                    200,
                    (WEB / asset).read_bytes(),
                    "text/plain"
                    if asset.endswith(".md")
                    else mimetypes.guess_type(asset)[0],
                )
            result = app.read(url.path, query)
            if url.path in ("/api/projects/download", "/api/projects/template"):
                return self.respond(200, result, "application/zip")
            return self.respond(200, result)
        if (
            self.headers.get("Origin") != "http://" + host
            or self.headers.get_content_type() != "application/json"
        ):
            raise Problem(403, "请从本机工作台提交")
        size = int(self.headers.get("Content-Length", "0"))
        # JSON escaping can expand one input byte to six characters.
        maximum = 400 * 1024 if url.path == "/api/plan" else 4096
        if url.path == "/api/datasets/split":
            maximum = 6 * 1024 * 1024 + 4096
        if url.path == "/api/custom/plan":
            maximum = 6 * (2 * MAX_SOURCE_BYTES + 2 * 65536) + 32 * 1024
        if url.path in ("/api/projects/inspect", "/api/assistant/prepare"):
            maximum = 25 * 1024 * 1024
        elif url.path in (
            "/api/assistant/apply",
            "/api/assistant/turn",
            "/api/assistant/preview",
            "/api/assistant/changes",
        ):
            maximum = 320 * 1024
        elif url.path == "/api/projects/selftest":
            maximum = 512 * 1024
        elif url.path == "/api/projects/plan":
            maximum = (512 + 64) * 1024
        if not 0 < size <= maximum:
            raise Problem(400, "请求大小超限")
        body = json.loads(self.rfile.read(size))
        if not isinstance(body, dict) or url.query:
            raise Problem(400, "无效请求")
        self.respond(200, app.write(url.path, body))

    def do_GET(self) -> None:
        try:
            self.dispatch()
        except Problem as exc:
            self.respond(exc.status, {"error": str(exc)})
        except (ValueError, TypeError, KeyError, RecursionError) as exc:
            messages = {
                "invalid_suggestion": "建议限 156 字，勿包含凭据、文件或调整评测协议的内容",
                "exhausted": "本轮已无剩余次数",
                "not_running": "本次搜索已经结束",
                "confirmation_required": "确认已失效，请重新核对记录",
                "source_drift": "项目已改变，请检查登记源码和基线",
            }
            error = messages.get(str(exc), "请检查输入、项目是否干净和记录格式")
            self.respond(400, {"error": error})
        except (OSError, RuntimeError, subprocess.SubprocessError):
            self.respond(500, {"error": "读取失败，请检查本地记录和项目状态"})

    do_POST = do_GET


@contextmanager
def serve(
    root: Path, data: Path, replay: Path | None, port: int, roots=()
) -> Iterator[ThreadingHTTPServer]:
    app = Workspace(root, data, replay, roots)
    with (app.data / ".server").open("ab") as handle:
        fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        try:
            with ThreadingHTTPServer(("127.0.0.1", port), Handler) as server:
                server.workspace = app
                yield server
        finally:
            app.close()


def main() -> None:
    root = WEB.parent
    args = argparse.ArgumentParser(description="Algo RSI 本机工作台")
    args.add_argument("--port", type=int, default=8788)
    args.add_argument("--replay", type=Path)
    args.add_argument("--data-dir", type=Path)
    args.add_argument(
        "--project-root",
        type=Path,
        action="append",
        default=[],
        help="额外登记一个可信的本机 Python 目录，可重复",
    )
    options = args.parse_args()
    replay = options.replay or root / "evidence/demo"
    if not (replay / "experiment.json").is_file():
        if options.replay:
            args.error("指定记录缺少 experiment.json")
        replay = None
    data = options.data_dir or Path(tempfile.gettempdir()) / "algo-rsi-workspace"
    try:
        with serve(root, data, replay, options.port, options.project_root) as server:
            print(
                f"http://127.0.0.1:{server.server_port}/  实验目录 {data}", flush=True
            )
            try:
                server.serve_forever()
            except KeyboardInterrupt:
                # Repeated Ctrl+C must not interrupt the join and release flock early.
                signal.signal(signal.SIGINT, signal.SIG_IGN)
    except BlockingIOError:
        args.error("该实验目录已有工作台在使用")


if __name__ == "__main__":
    main()
