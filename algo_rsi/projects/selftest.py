"""Exercise the configured judge with declared solver outputs on development data."""

from contextlib import nullcontext

from . import environment, generated, runner, scope, timed

_MAX_EXAMPLES = 8
_MAX_BYTES = 64 * 1024


def validate(examples, *, allow_case=False):
    scope.check(
        isinstance(examples, list) and len(examples) <= _MAX_EXAMPLES,
        f"评测器自测须提供 JSON 数组，最多 {_MAX_EXAMPLES} 个示例",
    )
    try:
        size = len(runner._encode(examples))
    except (ValueError, TypeError, RecursionError, UnicodeError, OverflowError):
        raise ValueError("评测器自测示例须为有效的 JSON") from None
    scope.check(size <= _MAX_BYTES, "评测器自测示例最多 64 KiB")
    names = set()
    for example in examples:
        scope.check(
            isinstance(example, dict)
            and example.keys() - {"case"} == {"name", "outputs", "score"},
            "每个示例须包含 name、outputs 和 score",
        )
        if "case" in example:
            scope.check(
                allow_case and isinstance(example["case"], dict),
                "仅生成的评测器支持单个 JSON 对象作为自测实例",
            )
        name = example["name"]
        scope.check(
            isinstance(name, str)
            and 0 < len(name.strip()) <= 64
            and name.isprintable()
            and name.strip() not in names,
            "示例名须唯一且为 1–64 个可见字符",
        )
        names.add(name.strip())
        scope.check(
            isinstance(example["outputs"], list)
            and 0 < len(example["outputs"]) <= runner._MAX_RUNS,
            "outputs 须按 run(payload) 调用顺序提供至少一项输出",
        )
        if "case" in example:
            scope.check(len(example["outputs"]) == 1, "单实例自测须提供一项输出")
        scope.check(
            example["score"] is None or runner._number(example["score"]),
            "score 须为有限主分，期望拒绝时填 null",
        )


def _check_example(sources, config, example, site, generated_judge):
    development = config["development"]
    if "case" in example:
        # The existing runner receives only this case as JSON on stdin. It
        # still executes the real judge with the same pristine Python sources.
        sources = {name: src for name, src in sources.items() if name != development}
        development = "rsi-synthetic-case.json"
        sources[development] = runner._encode([example["case"]]).decode()
    expected = example["score"]
    row = {"name": example["name"].strip(), "expectedScore": expected}
    try:
        result = runner.evaluate(
            sources,
            config["entry"],
            config["evaluator"],
            development,
            config["direction"],
            fixture_outputs=tuple(example["outputs"]),
            dependency_site=site,
        )
    except ValueError as error:
        return row | {"status": "error", "feedback": str(error)}
    # The fixed wrapper returns valid=False for both rule errors and rejections.
    if generated_judge:
        proof = result["artifacts"].get("feasibility")
        if not isinstance(proof, dict) or proof.get("checked") is not True:
            return row | {"status": "error", "feedback": result["feedback"]}
    received = result["score"]
    matched = (
        not result["valid"]
        if expected is None
        else (result["valid"] and received == expected)
    )
    return row | {
        "status": "passed" if matched else "failed",
        "valid": result["valid"],
        "score": received,
        "feedback": result["feedback"],
    }


def run(files, config, examples):
    """Only explicit judge rejections can satisfy a negative example."""
    generated_judge = config.get(
        "evaluator"
    ) == generated.ENTRY and generated.identified(files)
    validate(examples, allow_case=generated_judge)
    if not examples:
        return {"status": "untested", "execution": "not-run", "rows": []}
    if timed.matches(files, config):
        return {
            "status": "unavailable",
            "execution": "not-run",
            "rows": [],
            "message": "固定限时任务使用专用评测流程，暂不支持注入求解输出。",
        }
    if generated_judge:
        _, _, direction = generated.split(files[generated.FILENAME])
        scope.check(direction == config["direction"], "请保持评测器的评分方向不变")
    development = config["development"]
    scope.check(development != config.get("test"), "请选择与独立测试集不同的开发集")
    sources = {
        path: source
        for path, source in files.items()
        if path.endswith(".py") or path == development
    }
    setup = (
        environment.activate(files, config["environment"])
        if "environment" in config
        else nullcontext()
    )
    with setup as site:
        rows = [
            _check_example(sources, config, example, site, generated_judge)
            for example in examples
        ]
    outcomes = {row["status"] for row in rows}
    execution = "failed" if "error" in outcomes else "passed"
    if execution == "failed":
        status = "error"
    elif "failed" in outcomes:
        status = "failed"
    elif len({e["score"] is None for e in examples}) < 2:
        status = "incomplete"
    else:
        status = "passed"
    return {"status": status, "execution": execution, "rows": rows}
