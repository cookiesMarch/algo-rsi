"""Bounded local data only. Both formats share the same job schema."""

import csv
import io
import json
import re

LIMITS = {"id": 50, "duration": 1000, "weight": 100, "due": 1_000_000}
MAX_CASES = 6
MAX_BYTES = 64 * 1024


def validate_dataset(dataset: object) -> list[dict]:
    if not isinstance(dataset, list) or not 1 <= len(dataset) <= MAX_CASES:
        raise ValueError("请提供 1 至 6 个排程实例组成的数组")
    names = set()
    result = []
    for index, case in enumerate(dataset, 1):
        label = f"第 {index} 个实例"
        if not isinstance(case, dict) or case.keys() != {"name", "jobs"}:
            raise ValueError(f"{label}应仅包含 name 和 jobs")
        name = case["name"]
        if (
            not isinstance(name, str)
            or name != name.strip()
            or not re.fullmatch(r"[A-Za-z0-9一-鿿 _-]{1,40}", name)
        ):
            raise ValueError(
                f"{label}名称限 1 至 40 个中英文、数字、内部空格、短横线或下划线"
            )
        if name in names:
            raise ValueError(f"{label}名称重复")
        names.add(name)
        jobs = case["jobs"]
        if not isinstance(jobs, list) or not 1 <= len(jobs) <= LIMITS["id"]:
            raise ValueError(f"{label}应含 1 至 50 个作业")
        for pos, job in enumerate(jobs, 1):
            item = f"{label}第 {pos} 个作业"
            if not isinstance(job, dict) or job.keys() != LIMITS.keys():
                raise ValueError(f"{item}应仅包含 id、duration、weight、due")
            for key, maximum in LIMITS.items():
                if type(job[key]) is not int or not 1 <= job[key] <= maximum:
                    raise ValueError(f"{item}的 {key} 应为 1 至 {maximum} 的整数")
            if job["id"] != pos:
                raise ValueError(f"{item}的 id 应为 {pos}，从 1 起连续且不重复")
        result.append({"name": name, "jobs": [job.copy() for job in jobs]})
    return result


def _csv(text: str) -> list[dict]:
    rows = csv.reader(io.StringIO(text, newline=""), strict=True)
    if next(rows, None) != ["name", *LIMITS]:
        raise ValueError("CSV 表头应为 name,id,duration,weight,due")
    groups = {}
    for row in rows:
        if len(row) != 5:
            raise ValueError(f"CSV 第 {rows.line_num} 行应有 5 列")
        job = {}
        for key, cell in zip(LIMITS, row[1:], strict=True):
            if not re.fullmatch(r"[0-9]{1,7}", cell):
                raise ValueError(f"CSV 第 {rows.line_num} 行的 {key} 应为正整数")
            job[key] = int(cell)
        groups.setdefault(row[0], []).append(job)
    return [{"name": name, "jobs": jobs} for name, jobs in groups.items()]


def unique_fields(pairs: list[tuple[str, object]]) -> dict:
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError("JSON 中的字段名不能重复")
    return result


def parse_dataset(format: str, text: str) -> list[dict]:
    if not isinstance(text, str) or not text.strip():
        raise ValueError("请提供非空的 UTF-8 文件")
    try:
        size = len(text.encode())
    except UnicodeEncodeError:
        raise ValueError("请提供有效的 UTF-8 文本") from None
    if size > MAX_BYTES:
        raise ValueError("上传文件不能超过 64 KiB")
    text = text.removeprefix("\ufeff")
    if format == "json":
        try:
            data = json.loads(text, object_pairs_hook=unique_fields)
        except json.JSONDecodeError as exc:
            raise ValueError(
                f"JSON 第 {exc.lineno} 行第 {exc.colno} 列格式错误"
            ) from None
        except RecursionError:
            raise ValueError("JSON 嵌套过深") from None
        except ValueError:
            raise ValueError("JSON 含重复字段名或超长整数") from None
    elif format == "csv":
        try:
            data = _csv(text)
        except csv.Error:
            raise ValueError("CSV 引号或列格式错误") from None
    else:
        raise ValueError("只支持 JSON 或 CSV")
    return validate_dataset(data)
