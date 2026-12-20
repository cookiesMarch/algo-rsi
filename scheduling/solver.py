"""All jobs are available at time zero. Lower scores go first."""

from .priority import priority


def solve(instance: dict) -> dict:
    ranked = []
    for job in instance["jobs"]:
        value = priority(job["duration"], job["weight"], job["due"])
        ranked.append((value, job["id"]))
    return {"order": [job_id for _, job_id in sorted(ranked)], "calls": len(ranked)}
