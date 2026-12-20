"""Read-only projections of measured runs. Never used in search or replay."""

import json
import math
import re
from pathlib import Path

from algo_rsi.experiment.records import digest


def route_points(files, record):
    """Only pass plot coordinates for a supported development route artifact."""
    if not record["baseline"].get("artifacts", {}).get("routes"):
        return None
    # The bundled judge explicitly encodes routes as zero-based indices and
    # starts at (0, 0). An arbitrary routes artifact may use different IDs.
    judge = Path(__file__).resolve().parents[1] / "examples/projects/vrptw/judge.py"
    try:
        if (
            record["config"]["evaluator"] != "judge.py:evaluate"
            or files.get("judge.py") != judge.read_text()
        ):
            return None
        data = json.loads(files[record["config"]["development"]])
        if not isinstance(data, dict) or not isinstance(data.get("customers"), list):
            return None
        if not 2 <= len(data["customers"]) <= 100:
            return None
        points = [[item["x"], item["y"]] for item in data["customers"]]
        if all(
            type(v) in (int, float) and math.isfinite(v) and abs(v) < 1e12
            for point in points
            for v in point
        ):
            return points
    except (OSError, ValueError, KeyError, TypeError, OverflowError, RecursionError):
        pass
    return None


def _change(diff):
    lines = diff.splitlines()
    minus = [
        s[1:].strip() for s in lines if s.startswith("-") and not s.startswith("---")
    ]
    plus = [
        s[1:].strip() for s in lines if s.startswith("+") and not s.startswith("+++")
    ]
    if not plus and not minus:
        return None

    # Use the literal changed lines, keeping their order and marking truncation.
    def excerpt(parts):
        text = "\n".join(parts)
        return text if len(text) <= 240 else text[:239] + "…"

    return {"before": excerpt(minus), "after": excerpt(plus)}


def annotate(record, folder, *, project):
    """Summarize immutable details without loading an unbounded run into memory."""
    remaining = 4 * 1024**2
    # A winning ancestor may have lost to another branch in its own round.
    ancestors = {record.get("best")}
    for event in reversed(record["events"]):
        if event.get("phase") != "finished":
            continue
        if event["id"] in ancestors:
            ancestors.add(event.get("parent"))
        show_change = event["id"] in ancestors or event.get("verdict") == "promoted"
        if project and not show_change:
            continue
        detail = event
        if "detailHash" in event:
            key = event["detailHash"]
            if not re.fullmatch("[a-f0-9]{64}", key) or not re.fullmatch(
                "P[0-9]{2,4}", event["id"]
            ):
                continue
            path = folder / ((event["id"] if project else key) + ".json")
            try:
                if path.is_symlink():
                    continue
                size = path.stat().st_size
                if size > remaining:
                    continue
                remaining -= size
                detail = json.loads(path.read_bytes())
                if not isinstance(detail, dict) or digest(detail) != key:
                    continue
            except (OSError, TypeError, ValueError, RecursionError):
                continue
        if not project:
            response = (detail.get("receipt") or {}).get("response")
            if isinstance(response, dict) and isinstance(
                response.get("hypothesis"), str
            ):
                event["hypothesis"] = response["hypothesis"][:160]
        if show_change and isinstance(detail.get("diff"), str):
            event["change"] = _change(detail["diff"])
