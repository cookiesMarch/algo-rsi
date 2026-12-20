"""A run owns one private Git history. Only the algorithm is versioned."""

import json
import math
import re
import subprocess
import tempfile
from hashlib import sha256
from pathlib import Path

from algo_rsi import feasibility, proposal_context
from algo_rsi.agent import routing
from algo_rsi.agent.provider import check_model_text, matches_model
from algo_rsi.engine import BLOCKING_ERRORS
from algo_rsi.experiment.records import digest, now
from algo_rsi.experiment.records import save as atomic_save
from algo_rsi.limits import MAX_ATTEMPTS, MAX_SEARCH_CALLS, MAX_SOURCE_BYTES

from . import engine, generalization, runtime, strategy, worker
from .engine import SEARCH_POLICY
from .islands import Search

FIELDS = {
    "description",
    "goal",
    "direction",
    "algorithm",
    "evaluator",
    "format",
    "text",
    "limit",
}
MESSAGES = {
    "promoted": "严格改善，保留此版本",
    "rejected": "得分退化，保留亲本",
    "tie": "得分相同，保留亲本",
    "duplicate": "与已有算法重复",
    "invalid_candidate": "不满足运行约束或未通过评测",
    "invalid_response": "模型回复不符合提案格式",
    "timeout": "提案超时，已计入预算",
    "quota": "模型额度不足，已停止",
    "auth": "请检查本机 Codex 登录状态",
    "unavailable": "无法使用本机 Codex",
    "engine_error": "调度或评测中断",
    "cli_error": "Codex 调用失败",
    "invalid_events": "模型回执无法核实",
    "tool_use": "检测到不允许的工具请求",
    "output_limit": "模型输出超出限制",
}
SEARCH_MESSAGES = MESSAGES | {
    "promoted": "严格改善，更新全局最佳",
    "rejected": "得分落后于全局最佳，仍可参与种群选择",
    "tie": "与全局最佳同分，仍可参与种群选择",
}
STOP_MESSAGES = {
    "target": "已达到目标分",
    "time": "已达到实验时长上限",
    "insufficient_time": "剩余预算不足以完成一轮提案与完整求解",
    "iterations": "已达到有效迭代上限",
    "patience": "已达到连续无改善上限",
    "calls": "已用完模型调用预算",
    "manual": "已手动停止",
}


def messages_for(mode, search=True):
    messages = SEARCH_MESSAGES if search else MESSAGES
    if mode == "qoder":
        return {k: v.replace("Codex", "Qoder") for k, v in messages.items()}
    return messages


def check(ok):
    if not ok:
        raise ValueError("实验包与原始输入或实测结果不一致")


def search_status(reason):
    check(type(reason) is str)
    if reason in BLOCKING_ERRORS:
        return "blocked"
    check(reason in STOP_MESSAGES)
    return "stopped" if reason == "manual" else "completed"


def check_elapsed(value, after):
    check(
        type(value) in (int, float)
        and (type(value) is int or math.isfinite(value))
        and value >= after
    )


def create(inputs, key, *, replay_record=None, contextual=False):
    if replay_record is None:
        models = {"modelPolicy": routing.snapshot()}
    elif "modelPolicy" in replay_record:
        check("model" not in replay_record)
        routing.validate(replay_record["modelPolicy"])
        models = {"modelPolicy": replay_record["modelPolicy"]}
    else:
        models = {"model": routing.LEGACY_MODEL}
    policy = inputs.get("policy")
    fields, max_attempts = FIELDS, engine.LEGACY_MAX_ATTEMPTS
    if policy == engine.ATTEMPTS_POLICY:
        fields, max_attempts = FIELDS | {"policy"}, MAX_ATTEMPTS
    if policy == SEARCH_POLICY:
        fields, max_attempts = FIELDS | {"policy", "strategy"}, MAX_SEARCH_CALLS
    if "checkMode" in inputs:
        feasibility.validate_mode(inputs["checkMode"])
        fields = fields | {"checkMode"}
    if (
        inputs.keys() not in (fields, fields | {"testFormat", "testText"})
        or type(inputs["limit"]) is not int
        or not 1 <= inputs["limit"] <= max_attempts
    ):
        raise ValueError(f"请完整提供四类输入及 1–{max_attempts} 次提案上限")
    if any(type(inputs[k]) is not str for k in inputs.keys() - {"limit", "strategy"}):
        raise ValueError("输入格式有误")
    if policy == SEARCH_POLICY:
        strategy.validate(inputs["strategy"])
    if any(
        not inputs[k].strip() or len(inputs[k]) > 1000 for k in ("description", "goal")
    ):
        raise ValueError("请填写问题和目标，每项 1–1000 字")
    if inputs["direction"] not in ("min", "max") or inputs["format"] not in (
        "json",
        "csv",
    ):
        raise ValueError("请选择评分方向和数据格式")
    check_model_text(inputs[k] for k in ("description", "goal", "algorithm"))
    source_limit = MAX_SOURCE_BYTES if policy else runtime.LEGACY_SOURCE_BYTES
    for kind in ("algorithm", "evaluator"):
        runtime.check_size(inputs[kind], source_limit)
        inputs[kind] = inputs[kind].replace("\r\n", "\n")
        runtime.validate_source(inputs[kind], kind, source_limit=source_limit)
    cases = runtime.parse_data(inputs["format"], inputs["text"])
    tests = (
        generalization.prepare(cases, inputs["testFormat"], inputs["testText"])
        if "testText" in inputs
        else []
    )
    baseline = runtime.evaluate(
        inputs["algorithm"], inputs["evaluator"], cases, inputs.get("checkMode")
    )
    if not baseline["valid"]:
        invalid = [
            str(i) for i, score in enumerate(baseline["scores"], 1) if score is None
        ]
        proof = baseline.get("artifacts", {}).get("feasibility", {})
        reasons = [
            f"第 {r['index']} 例{r['reason']}"
            for r in proof.get("rows", [])
            if r.get("reason")
        ]
        if reasons:
            raise ValueError("初始算法未通过全部实例，" + "，".join(reasons[:6]))
        suffix = "追加检查未通过" if proof.get("passed") is False else "评测无效"
        raise ValueError(
            "初始算法未通过全部实例，第 "
            + "、".join(invalid)
            + " 例"
            + suffix
            + "，请核对算法、数据与评测函数"
        )
    binding = {
        "inputs": inputs,
        "baseline": baseline,
        "count": len(cases),
        "datasetSha256": digest(cases),
        "mode": routing.provider_of(models.get("modelPolicy", {})),
        **models,
        "rules": digest(runtime.RULES if policy else runtime.LEGACY_RULES),
    }
    if contextual or (replay_record is not None and "proposalContext" in replay_record):
        binding["proposalContext"] = proposal_context.upload(
            inputs["algorithm"], cases, inputs["format"]
        )
    record = dict(
        binding,
        token=digest(binding),
        id=key,
        createdAt=now(),
        testCount=len(tests),
        testSha256=digest(tests) if tests else None,
        generalization=sealed(inputs),
        selected="P00",
        selectedSource=inputs["algorithm"],
        events=[],
        status="running",
        best="P00",
        bestSource=inputs["algorithm"],
        reason="基线已完成，等待提案",
    )
    if policy == SEARCH_POLICY:
        record.update(elites=["P00"], stopReason=None, elapsed=0)
    return record


def save(folder: Path, record):
    atomic_save(folder / "record.json", dict(record, digest=digest(record)))


DETAIL_FIELDS = frozenset({"source", "receipt", "feedback", "diff", "elites"})


def persist_detail(folder: Path, event: dict) -> dict:
    """One immutable detail per completed proposal. The journal binds its hash."""
    detail = {k: v for k, v in event.items() if k in DETAIL_FIELDS}
    key = digest(detail)
    atomic_save(folder / (key + ".json"), detail)
    return {k: v for k, v in event.items() if k not in DETAIL_FIELDS} | {
        "detailHash": key
    }


def load(folder: Path, *, pick: str | None = None):
    """Full evidence for verification, or one proposal for the interactive view."""
    item = json.loads((folder / "record.json").read_bytes())
    check(item.pop("digest", None) == digest(item))
    if pick == "latest" and item["events"]:
        pick = item["events"][-1]["id"]
    for event in item["events"]:
        if "detailHash" not in event or (pick is not None and event["id"] != pick):
            continue
        key = event.pop("detailHash")
        check(isinstance(key, str) and re.fullmatch("[0-9a-f]{64}", key))
        path = folder / (key + ".json")
        check(not path.is_symlink() and path.is_file())
        detail = json.loads(path.read_bytes())
        check(isinstance(detail, dict) and detail.keys() <= DETAIL_FIELDS)
        check(digest(detail) == key and not detail.keys() & event.keys())
        event.update(detail)
    return item


def git(folder, *args):
    return subprocess.check_output(
        ["git", "-C", str(folder / "versions"), *args],
        timeout=20,
        stderr=subprocess.PIPE,
    ).decode()


def commit(folder, label, source, parent=None):
    repo = folder / "versions"
    if parent is None:
        repo.mkdir(mode=0o700)
        git(folder, "init", "-q")
    else:
        git(folder, "switch", "-q", "--detach", parent)
    (repo / "algorithm.py").write_bytes(source.encode())
    git(folder, "add", "--", "algorithm.py")
    git(
        folder,
        "-c",
        "user.name=Algo RSI",
        "-c",
        "user.email=local@example.invalid",
        "commit",
        "-qm",
        label,
    )
    sha = git(folder, "rev-parse", "HEAD").strip()
    check(git(folder, "show", sha + ":algorithm.py") == source)
    return sha


def difference(folder, parent, child):
    for ref in (parent, child):
        check(re.fullmatch("[0-9a-f]{40}", ref))
    check(git(folder, "rev-parse", child + "^").strip() == parent)
    check(git(folder, "diff", "--name-only", parent, child).strip() == "algorithm.py")
    return git(
        folder, "diff", "--no-ext-diff", "--no-textconv", "--full-index", parent, child
    )


ARCHIVE = Path(__file__).resolve().parents[2] / "evidence/custom"


def sealed(inputs):
    return {
        "passed": False,
        "reason": "sealed" if "testText" in inputs else "not_provided",
    }


def report(inputs, source):
    # The holdout never enters the search worker or its feedback.
    try:
        return generalization.assess(
            inputs["algorithm"],
            source,
            inputs["evaluator"],
            runtime.parse_data(inputs["testFormat"], inputs["testText"]),
            inputs["direction"],
        )
    except (ValueError, ArithmeticError):
        return {"passed": False, "reason": "failed"}


def archived_diff(parent, child):
    with tempfile.TemporaryDirectory() as temp:
        for key, source in [("a", parent), ("b", child)]:
            target = Path(temp) / key / "algorithm.py"
            target.parent.mkdir()
            target.write_bytes(source.encode())
        result = subprocess.run(
            [
                "git",
                "diff",
                "--no-index",
                "--no-ext-diff",
                "--no-textconv",
                "--full-index",
                "--no-prefix",
                "a/algorithm.py",
                "b/algorithm.py",
            ],
            cwd=temp,
            check=False,
            capture_output=True,
            timeout=10,
        )
        check(result.returncode == 1)
        return result.stdout.decode()


def supplement():
    return json.loads((ARCHIVE / "independent.json").read_bytes())


def verify(folder):
    record = load(folder)
    check(record.get("status") in ("stopped", "completed", "blocked"))
    inputs = record["inputs"]
    original = create(dict(inputs), record["id"], replay_record=record)
    check(inputs == original["inputs"])
    policy, limit = inputs.get("policy"), inputs["limit"]
    for name in (
        "token",
        "baseline",
        "count",
        "datasetSha256",
        "modelPolicy" if "modelPolicy" in original else "model",
        "rules",
        "mode",
    ):
        check(digest(record[name]) == digest(original[name]))
    if "proposalContext" in original:
        check(digest(record["proposalContext"]) == digest(original["proposalContext"]))
    proof = (
        original["baseline"]["artifacts"]["feasibility"]
        if "checkMode" in inputs
        else None
    )
    check(digest(record.get("preflight", {}).get("feasibility")) == digest(proof))
    cases = runtime.parse_data(inputs["format"], inputs["text"])
    best, source, score = "P00", inputs["algorithm"], record["baseline"]["score"]
    portable = folder.resolve() == ARCHIVE
    ref = record["base"]
    check(
        re.fullmatch("[0-9a-f]{40}", ref)
        and (portable or git(folder, "show", ref + ":algorithm.py") == source)
    )
    feedback, seen = [], {worker.source_key(source)}
    parents = {best: (source, score, ref)}
    replay = None
    if policy == SEARCH_POLICY:
        replay = Search(inputs["strategy"], source, score, inputs["direction"])
    if limit > 4:
        check(
            type(record.get("confirmedLimit")) is int
            and record["confirmedLimit"] == limit
        )
    else:
        check("confirmedLimit" not in record)
    rows = record["events"]
    check(len(rows) % 2 == 0)
    valid = stale = elapsed = 0
    elites = ["P00"]
    verdict = None

    def expected_stop(attempts, seconds):
        return strategy.stop_reason(
            inputs["strategy"],
            limit=limit,
            attempts=attempts,
            valid=valid,
            stale=stale,
            best=score,
            direction=inputs["direction"],
            elapsed=seconds,
        )

    for i in range(1, len(rows) // 2 + 1):
        start, event = rows[2 * i - 2 : 2 * i]
        label = f"P{i:02d}"
        check(i <= limit and verdict not in BLOCKING_ERRORS)
        if replay is not None:
            check(expected_stop(i - 1, elapsed) is None)
            parent, island = replay.select(i)
            check(
                type(start.get("island")) is int
                and type(event.get("island")) is int
                and start["island"] == event["island"] == island
            )
            # Legacy records did not store migration metadata.
            lineage = replay.lineage()
            if lineage.keys() & (start.keys() | event.keys()):
                for key, value in lineage.items():
                    check(
                        all(
                            type(row.get(key)) is type(value) and row[key] == value
                            for row in (start, event)
                        )
                    )
            check_elapsed(event.get("elapsed"), elapsed)
            elapsed = event["elapsed"]
        else:
            check(not engine.complete(policy, limit, i - 1, valid))
            parent = best
        parent_source, parent_score, parent_ref = parents[parent]
        check(start["phase"] == "started" and event["phase"] == "finished")
        check(
            start["id"] == event["id"] == label
            and start["parent"] == event["parent"] == parent
        )
        receipt = event["receipt"]
        check(isinstance(receipt, dict))
        expected_model = routing.LEGACY_MODEL
        if "modelPolicy" in original:
            expected_model = routing.pick(original["modelPolicy"], i)
            check(
                start.get("requestedModel")
                == event.get("requestedModel")
                == expected_model
            )
        else:
            check("requestedModel" not in start and "requestedModel" not in event)
        check(
            matches_model(
                receipt,
                expected_model,
                strict="modelPolicy" in original,
                provider=original["mode"],
            )
        )
        prompt = engine.build_prompt(
            description=inputs["description"],
            goal=inputs["goal"],
            direction=inputs["direction"],
            source=parent_source,
            parent=parent,
            parent_score=parent_score,
            id=label,
            remaining=limit + 1 - i,
            feedback=feedback,
            policy=policy,
            read_only=original.get("proposalContext"),
        )
        check(event["feedback"] == feedback and receipt["prompt"] == prompt)
        check(receipt["prompt_sha256"] == sha256(prompt.encode()).hexdigest())
        candidate = event.get("source")
        result = None
        if candidate is not None:
            decoded = engine.decode_proposal(
                receipt["response_text"], seen_keys=seen, policy=policy
            )
            check(decoded == receipt["response"] and decoded["source"] == candidate)
            check(receipt["status"] == "ok")
            sha = event["sha"]
            if portable:
                check(archived_diff(parent_source, candidate) == event["diff"])
            else:
                check(difference(folder, parent_ref, sha) == event["diff"])
                check(git(folder, "show", sha + ":algorithm.py") == candidate)
            seen.add(worker.source_key(candidate))
            try:
                result = runtime.evaluate(
                    candidate,
                    inputs["evaluator"],
                    cases,
                    inputs.get("checkMode") if policy == SEARCH_POLICY else None,
                )
            except ValueError:
                result = None
            check(digest(result) == digest(event.get("evaluation")))
            if result and result["valid"]:
                valid += 1
                value = result["score"]
                parents[label] = (candidate, value, sha)
                won = value < score if inputs["direction"] == "min" else value > score
                verdict = "promoted" if won else "tie" if value == score else "rejected"
                check(event["verdict"] == verdict)
                if won:
                    best, source, score = label, candidate, value
                    stale = 0
                else:
                    stale += 1
            else:
                check(event["verdict"] == "invalid_candidate")
        else:
            check(
                receipt["status"] == event["verdict"]
                and event.get("evaluation") is None
                and receipt.get("response") is None
                and receipt.get("response_text") is None
                and (
                    event["verdict"] in BLOCKING_ERRORS
                    or event["verdict"] in ("invalid_response", "duplicate", "timeout")
                )
            )
        verdict = event["verdict"]
        check(event["best"] == best)
        if replay is not None:
            replay_best, elites = replay.apply(i, candidate, result)
            check(
                best == replay_best
                and event.get("elites") == elites
                and event.get("reason") == messages_for(original["mode"])[verdict]
            )
        feedback.append(engine.feedback_for(event, parent_score))
        if replay is not None:
            feedback = feedback[-8:]
    check(record["best"] == best and record["bestSource"] == source)
    check((folder / "best.py").read_bytes() == source.encode())
    if replay is not None:
        reason = record.get("stopReason")
        finished_elapsed = record.get("elapsed")
        check_elapsed(finished_elapsed, elapsed)
        decision_at = record.get("decisionAt")
        check(
            type(decision_at) is str
            and record["confirmedAt"] <= decision_at <= record["completedAt"]
            and (not rows or rows[-1]["at"] <= decision_at)
        )
        requested = record.get("stopRequestedAt")
        if "stopRequestedAt" in record:
            check(
                type(requested) is str
                and record["confirmedAt"] <= requested <= decision_at
                and all(start["at"] <= requested for start in rows[::2])
            )
        if verdict in BLOCKING_ERRORS:
            expected = verdict
        elif requested is not None:
            expected = "manual"
        else:
            expected = expected_stop(len(rows) // 2, finished_elapsed)
        check(
            reason == expected
            and record["status"] == search_status(reason)
            and record.get("elites") == elites
        )
    else:
        if verdict in BLOCKING_ERRORS:
            check(record["status"] == "blocked")
        if record["status"] == "completed":
            check(engine.complete(policy, limit, len(rows) // 2, valid))
    if policy is not None or "generalization" in record or "testText" in inputs:
        check(
            {"generalization", "testSha256", "testCount", "selected", "selectedSource"}
            <= record.keys()
        )
        check(
            original["testSha256"] == record["testSha256"]
            and original["testCount"] == record["testCount"]
        )
        expected = sealed(inputs)
        should_open = (
            record["status"] == "completed"
            and valid >= 2
            and best != "P00"
            and "testText" in inputs
        )
        if should_open:
            check(
                record["frozen"] == best
                and rows[-1]["at"] <= record["frozenAt"] <= record["completedAt"]
                and (replay is None or record["decisionAt"] <= record["frozenAt"])
            )
            expected = report(inputs, source)
        else:
            check(not record.get("frozen"))
        check(digest(record["generalization"]) == digest(expected))
        check(record["selected"] == (best if expected["passed"] else "P00"))
        selected = source if expected["passed"] else inputs["algorithm"]
        check(
            record["selectedSource"] == selected
            and (folder / "selected.py").read_bytes() == selected.encode()
        )
    if portable:
        extra = supplement()
        tests = generalization.prepare(cases, "csv", extra["testText"])
        check(extra["id"] == record["id"] and best == extra["candidate"])
        check(digest(tests) == extra["testSha256"])
        measured = report(
            dict(inputs, testText=extra["testText"], testFormat="csv"), source
        )
        check(digest(measured) == digest(extra["assessment"]))
    return {"verified": True}
