"""Optional, ordered holdout split. Use each adapter's own parsing and checks."""

import csv
import io
import json

from .custom import generalization, runtime
from .projects import child, scope, task


def _csv_parts(text, keep):
    # Slice at a parsed record boundary to retain quoting, CRLF and text IDs.
    source = io.StringIO(text, newline="")
    if text.startswith("\ufeff"):
        source.seek(1)
    reader = csv.reader(source, strict=True)
    next(reader)
    header = source.tell()
    for row in reader:
        if row:
            keep -= 1
            if not keep:
                break
    cut = source.tell()
    raw = source.getvalue()
    return raw[:cut], raw[:header] + raw[cut:]


def _project_cases(format, text):
    scope.tree({"source." + format: text})
    try:
        return child._data("." + format, text)
    except (ValueError, csv.Error, RecursionError, OverflowError):
        raise ValueError("请检查项目数据的 JSON 或 CSV 格式") from None


def split(format: str, text: str, count: int, *, upload: bool) -> dict:
    """Reserve the last count records without changing the user's original file."""
    if format not in ("json", "csv") or type(upload) is not bool:
        raise ValueError("请选择 JSON 或 CSV 数据和导入方式")
    if type(count) is not int or count < 1:
        raise ValueError("留出数量须为正整数")
    rows = runtime.parse_data(format, text) if upload else _project_cases(format, text)
    if not isinstance(rows, list) or len(rows) < 2:
        raise ValueError("划分至少需要两例，可直接使用单数据集")
    keep = len(rows) - count
    if keep < 1:
        raise ValueError(f"共有 {len(rows)} 例，开发集至少保留一例")
    if format == "csv":
        dev, test = _csv_parts(text, keep)
    else:
        dev = json.dumps(rows[:keep], ensure_ascii=False, separators=(",", ":"))
        test = json.dumps(rows[keep:], ensure_ascii=False, separators=(",", ":"))

    # Check the exact serialized data that will reach the two evaluator passes.
    try:
        if upload:
            generalization.prepare(runtime.parse_data(format, dev), format, test)
        else:
            a, b = "development." + format, "test." + format
            files = scope.tree({a: dev, b: test})
            task.disjoint(files, a, b)
    except ValueError as exc:
        raise ValueError(f"{exc}。可改用单数据集") from None
    return {
        "development": dev,
        "test": test,
        "developmentCount": keep,
        "testCount": count,
    }
