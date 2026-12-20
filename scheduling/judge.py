"""Trusted evaluation receives the original jobs and the proposed order only."""


def score(instance: dict, order: list, *, check_missing: bool = True) -> dict:
    def reject(error: str) -> dict:
        return {"valid": False, "errors": [error], "weightedCompletion": None}

    jobs = instance.get("jobs") if isinstance(instance, dict) else None
    if not isinstance(jobs, list) or not jobs:
        return reject("作业列表为空或无效")
    for index, job in enumerate(jobs, 1):
        if (
            not isinstance(job, dict)
            or any(
                type(job.get(field)) is not int or job[field] < 1
                for field in ("id", "duration", "weight", "due")
            )
            or job["id"] != index
        ):
            return reject("作业编号、加工时长、权重或交期无效")
    if not isinstance(order, list):
        return reject("排序须为作业编号数组")
    seen = set()
    completion = cost = 0
    for job_id in order:
        if type(job_id) is not int or not 1 <= job_id <= len(jobs):
            return reject("未知作业编号")
        if job_id in seen:
            return reject(f"重复作业 {job_id}")
        seen.add(job_id)
        job = jobs[job_id - 1]
        completion += job["duration"]
        cost += completion * job["weight"]
    if check_missing and len(seen) != len(jobs):
        return reject(f"漏排 {len(jobs) - len(seen)} 个作业")
    return {"valid": True, "errors": [], "weightedCompletion": cost}


def probe(*, check_missing: bool) -> list[dict]:
    sample = {
        "jobs": [
            {"id": 1, "duration": 2, "weight": 1, "due": 1},
            {"id": 2, "duration": 3, "weight": 3, "due": 2},
        ]
    }
    probes = []
    for name, order, expected in [
        ("已知代价", [1, 2], 17),
        ("交换作业", [2, 1], 14),
        ("漏排作业", [1], "漏排"),
        ("重复作业", [1, 2, 2], "重复"),
        ("未知作业", [1, 3], "未知"),
    ]:
        result = score(sample, order, check_missing=check_missing)
        actual = (
            result["weightedCompletion"]
            if result["valid"]
            else "、".join(result["errors"])
        )
        if isinstance(expected, int):
            passed = result["valid"] and actual == expected
        else:
            passed = not result["valid"] and expected in actual
        probes.append(
            {
                "name": name,
                "passed": passed,
                "detail": f"预期{expected}，实际{actual}",
                "instance": sample,
                "order": order,
                "result": result,
            }
        )
    return probes
