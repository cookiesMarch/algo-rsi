"""Recover feasibility evidence from saved outputs for known judge contracts."""

import hashlib
import math
from pathlib import Path

from .child import _data

# Fingerprint the reviewed, self-contained examples/projects/vrptw/judge.py.
# A modified judge needs its own review before we interpret saved results.
_ROUTE_JUDGE = "4890a9d0fb061b40c84da37e843d70c6880911de95ca16eaed492e4435a554b0"
_EXAMPLE_DEV = "5227b26c9bcd1ff1d5443dddaee2e096f023925f41a7e3ef3299ef04e842230f"
_CHECKS = ["路线格式", "客户唯一覆盖", "车辆容量", "服务开始时间窗", "按时回仓"]
_REJECTIONS = {
    "请返回非空路线列表。": _CHECKS[0],
    "每车至少访问一位客户。": _CHECKS[0],
    "客户编号重复或越界。": _CHECKS[1],
    "存在漏送客户。": _CHECKS[1],
    "车辆超载。": _CHECKS[2],
    "未在时间窗内开始服务。": _CHECKS[3],
    "回仓超时。": _CHECKS[4],
}


def _matches(source, fingerprint):
    return (
        isinstance(source, str)
        and hashlib.sha256(source.encode("utf-8")).hexdigest() == fingerprint
    )


def _judge(files, config):
    name, _, function = config.get("evaluator", "").partition(":")
    if (
        name.endswith(".py")
        and function == "evaluate"
        and config.get("direction") == "min"
        and _matches(files.get(name), _ROUTE_JUDGE)
    ):
        return name


def _number(value):
    return type(value) in (int, float) and math.isfinite(value)


def _instance(text):
    data = _data(".json", text)
    for name in ("capacity", "return_by", "service"):
        if not _number(data[name]) or data[name] < 0:
            raise ValueError("Invalid route instance")
    customers = data["customers"]
    if not isinstance(customers, list) or not customers:
        raise ValueError("Invalid customers")
    for stop in customers:
        if (
            not all(_number(stop[key]) for key in ("x", "y", "ready", "due", "demand"))
            or stop["demand"] < 0
            or not 0 <= stop["ready"] <= stop["due"]
        ):
            raise ValueError("Invalid stop")
    return data


def _measure(data, routes):
    """Independently reconstruct capacity, timing and metrics from index routes."""
    if not isinstance(routes, list) or not routes:
        raise ValueError("请返回非空路线列表。")
    customers = data["customers"]
    seen = set()
    distance = waiting = 0
    for route in routes:
        if not isinstance(route, list) or not route:
            raise ValueError("每车至少访问一位客户。")
        x = y = load = departure = 0
        for customer in route:
            if (
                type(customer) is not int
                or not 0 <= customer < len(customers)
                or customer in seen
            ):
                raise ValueError("客户编号重复或越界。")
            seen.add(customer)
            stop = customers[customer]
            load += stop["demand"]
            if load > data["capacity"]:
                raise ValueError("车辆超载。")
            leg = abs(x - stop["x"]) + abs(y - stop["y"])
            arrival = departure + leg
            start = max(stop["ready"], arrival)
            if start > stop["due"]:
                raise ValueError("未在时间窗内开始服务。")
            departure = start + data["service"]
            waiting += start - arrival
            distance += leg
            x, y = stop["x"], stop["y"]
        home = abs(x) + abs(y)
        if departure + home > data["return_by"]:
            raise ValueError("回仓超时。")
        distance += home
    if len(seen) != len(customers):
        raise ValueError("存在漏送客户。")
    return {"vehicles": len(routes), "distance": distance, "waiting": waiting}


def _route_result(data, result, judge):
    if not isinstance(result, dict) or result.get("direction") != "min":
        return None
    if result.get("valid") is False and "score" in result and result["score"] is None:
        reason = result.get("feedback")
        if isinstance(reason, str) and reason in _REJECTIONS:
            return {
                "passed": False,
                "source": judge,
                "checks": [_REJECTIONS[reason]],
                "reason": reason,
            }
    if result.get("valid") is not True:
        return None
    artifacts = result.get("artifacts")
    if not isinstance(artifacts, dict) or "routes" not in artifacts:
        return None
    source = "独立路线复核"
    try:
        metrics = _measure(data, artifacts["routes"])
    except ValueError as error:
        reason = str(error)
        return {
            "passed": False,
            "source": source,
            "checks": [_REJECTIONS[reason]],
            "reason": reason,
        }
    actual = result.get("metrics")
    score = result.get("score")
    if (
        isinstance(actual, dict)
        and _number(score)
        and score == 50 * metrics["vehicles"] + metrics["distance"]
        and all(
            _number(actual.get(key)) and actual[key] == v for key, v in metrics.items()
        )
    ):
        return {
            "passed": True,
            "source": source,
            "checks": list(_CHECKS),
            "reason": "已保存路线满足业务约束，重算主分与评测记录一致。",
        }
    return None


def development(files, config, baseline, events):
    """Project check evidence without loading a judge or touching the holdout."""
    try:
        judge = _judge(files, config)
        name = config.get("development", "")
        if (
            not judge
            or name == config.get("test")
            or Path(name).suffix.lower() != ".json"
        ):
            return {}
        data = _instance(files[name])
    except (
        KeyError,
        TypeError,
        ValueError,
        OverflowError,
        AttributeError,
        RecursionError,
    ):
        return {}
    evidence = {}
    rows = [("P00", baseline)]
    rows.extend(
        (event["id"], event.get("evaluation"))
        for event in (events if isinstance(events, (list, tuple)) else ())
        if isinstance(event, dict)
        and event.get("phase") == "finished"
        and isinstance(event.get("id"), str)
        and event["id"] != "P00"
    )
    for key, value in rows:
        try:
            if result := _route_result(data, value, judge):
                evidence[key] = result
        except OverflowError:
            continue
    return evidence


def examples(files, config):
    """Pre-fill specific judge self-tests for the exact reviewed example data."""
    try:
        name = config.get("development", "")
        if (
            not _judge(files, config)
            or name == config.get("test")
            or Path(name).suffix.lower() != ".json"
            or not _matches(files.get(name), _EXAMPLE_DEV)
        ):
            return []
    except (TypeError, ValueError, AttributeError):
        return []
    return [
        {"name": "可行路线", "outputs": [[[0, 1, 3], [2, 4, 5]]], "score": 158},
        {"name": "漏送", "outputs": [[[0, 1, 3], [2, 4]]], "score": None},
        {"name": "重复客户", "outputs": [[[0, 0]]], "score": None},
        {"name": "超载", "outputs": [[[0, 1], [2, 3, 4, 5]]], "score": None},
        {"name": "服务时间窗违规", "outputs": [[[0], [1, 2, 3, 4, 5]]], "score": None},
        {"name": "空路线", "outputs": [[[]]], "score": None},
    ]
