"""Evidence for business constraints, distinct from scores and independent review."""

from . import checks


def _rule(path, source, checker):
    prefix, _, _ = source.rpartition("def feasible(")
    return {
        "source": path,
        "line": prefix.count("\n") + 1,
        "label": "用户定义的可行性检查",
        "code": checker.strip()[:640],
    }


def describe(files, entry, upload):
    from .custom.runtime import CHECK_MARKER
    from .projects import generated, supplement

    path, _, _ = entry.partition(":")
    source = files.get(path, "")
    kind, checker = "inline", ""
    original, target = source, entry
    if upload and CHECK_MARKER in source:
        original, _, checker = source.partition(CHECK_MARKER)
        kind = "supplement"
    elif not upload and entry == generated.ENTRY and generated.identified(files):
        kind, checker = "generated", generated.split(source)[0]
    elif not upload and supplement.identified(files, {"evaluator": entry}):
        original, name, checker = supplement.split(source)
        target = path + ":" + name
        kind = "supplement"
    if checker:
        rules = [_rule(path, source, checker) | {"role": "checker"}]
        if kind == "supplement":
            existing = checks.analyze(files | {path: original}, target, upload=upload)
            rules.extend(
                rule | {"static": existing["state"] != "recognized"}
                for rule in existing["rules"]
            )
        return {
            "kind": kind,
            "state": "recognized",
            "rules": rules,
            "note": "将执行已配置的检查，并沿用原评分。",
        }
    if not source:
        return {
            "kind": kind,
            "state": "missing",
            "rules": [],
            "note": "尚未配置评测器。",
        }
    return checks.analyze(files, entry, upload=upload) | {"kind": kind}


def validate_mode(mode):
    if mode not in ("auto", "waived"):
        raise ValueError("请核对可行性检查设置")
    return mode


def _base(info, mode):
    validate_mode(mode)
    status = "missing" if info["state"] == "missing" else "review"
    note = info["note"]
    if mode == "waived":
        if status != "missing":
            raise ValueError("已发现检查逻辑，请保留检查并重新确认评测设置")
        status, note = (
            "waived",
            "用户确认本任务无需可行性检查。评测器原有拒绝条件仍然有效。",
        )
    return {
        "version": 1,
        "status": status,
        "mode": mode,
        "kind": info["kind"],
        "rules": info["rules"],
        "rows": [],
        "note": note,
    }


def observable(info):
    if info["state"] != "recognized":
        return {}
    return {
        rule["line"]: rule["label"]
        for rule in info["rules"]
        if not rule.get("static") and rule.get("role") != "checker"
    }


def file_report(info, mode, scores, flags, traces):
    """Match observed guard outcomes from this call, never re-run an expression."""
    report = _base(info, mode)
    supplement = flags is not None
    rules = observable(info)
    if not supplement and (not rules or info["state"] != "recognized"):
        return report
    rows = report["rows"]
    for i, score in enumerate(scores):
        reason = ""
        if supplement and not flags[i]:
            passed, reason = False, "追加检查未通过"
        elif rules:
            seen = dict(traces[i])
            failed = next((line for line in rules if seen.get(line) is True), None)
            if failed is not None:
                passed, reason = False, f"{rules[failed]}（评测器第 {failed} 行）"
            elif score is not None and all(seen.get(line) is False for line in rules):
                passed = True
            else:
                passed, reason = None, "未取得完整执行证据"
        elif score is None:
            passed, reason = None, "通过追加检查，但原评测器拒绝了结果"
        else:
            passed = True
        row = {"index": i + 1, "passed": passed}
        if reason:
            row["reason"] = reason
        rows.append(row)
    if any(row["passed"] is False for row in rows):
        report.update(status="failed", note="有实例未通过检查。")
    elif rows and all(row["passed"] is True for row in rows):
        report.update(status="passed", note="仅覆盖本次执行的规则，不代表独立复评。")
    else:
        report.update(note="部分实例缺少完整执行证据。")
    return report | {
        "checked": report["status"] in ("passed", "failed"),
        "passed": report["status"] == "passed",
    }


def project_report(files, config, result, mode):
    """Only fixed runners can attest a user rule. A custom judge can self-report."""
    info = describe(files, config["evaluator"], False)
    proof = result.get("artifacts", {}).get("feasibility")
    declared = isinstance(proof, dict) and proof.get("checked") is True
    if declared and mode == "waived":
        raise ValueError("评测器已声明可行性检查，请保留检查")
    report = _base(info, mode)
    if declared:
        passed = proof.get("passed") is True and result["valid"] is True
        report.update(status="passed" if passed else "failed")
        if info["kind"] == "inline":
            report.update(
                kind="declared", note="由评测器声明。静态识别的规则未逐项核验。"
            )
        else:
            report.update(note="按用户规则执行，独立复评另行报告。")
            if info["kind"] == "generated" and passed:
                report["rows"] = [
                    {"index": i + 1, "passed": True}
                    for i in range(len(result["artifacts"]["scores"]))
                ]
    elif report["status"] == "review":
        report["note"] = "仅静态识别，未取得逐项执行证据。可在助手中核对或追加检查。"
    return report
