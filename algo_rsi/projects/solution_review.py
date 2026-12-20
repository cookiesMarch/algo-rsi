"""Read operator-verified solution checks, separate from selection and replay."""

import json
import math
import os
from stat import S_ISREG

from algo_rsi.experiment.records import digest

from . import history
from .scope import check, unique

_MEASUREMENTS = ("saved", "recheck", "rerun")
_FIELDS = {"schema", "id", "record", "version", "detailHash", "metric", *_MEASUREMENTS}


def _read(root, key):
    check(history.ID.fullmatch(key) and not root.is_symlink())
    path = root / f"{key}.json"
    with os.fdopen(
        os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb"
    ) as source:
        check(S_ISREG(os.fstat(source.fileno()).st_mode))
        raw = source.read(8193)
    check(len(raw) <= 8192)
    data = json.loads(raw, object_pairs_hook=unique)
    check(isinstance(data, dict))
    expected = data.pop("digest")
    check(data.keys() == _FIELDS and expected == digest(data))
    check(type(data["schema"]) is int and data["schema"] == 1 and data["id"] == key)
    return data


def _number(value):
    return type(value) in (int, float) and math.isfinite(value)


def view(data, folder, record):
    if record["status"] not in ("completed", "stopped"):
        return None
    try:
        review = _read(data / "solution-reviews", folder.name)
        # Offline records may already have display-only wording in their reason.
        original = history.load(folder) if record["mode"] == "offline" else record
        check(review["record"] == digest(original))
        version, metric = review["version"], review["metric"]
        check(version == original["best"] and isinstance(metric, str) and metric)
        if version == "P00":
            evaluation = original["baseline"]
            expected = original["initial"]
        else:
            event = next(row for row in original["events"] if row["id"] == version)
            evaluation = event["evaluation"]
            expected = event["detailHash"]
        check(review["detailHash"] == expected)
        history.select(folder, original, version)  # Verify the version still matches.
        score, value = evaluation["score"], evaluation["metrics"][metric]
        check(evaluation["valid"] is True and _number(score) and _number(value))
        result = {"version": version, "metric": metric}
        for name in _MEASUREMENTS:
            row = review[name]
            check(isinstance(row, dict) and row.keys() == {"score", "value", "valid"})
            check(
                row["valid"] is True and _number(row["score"]) and _number(row["value"])
            )
            if name != "rerun":
                check(row["score"] == score and row["value"] == value)
            result[name] = row["value"]
        return result
    except (
        OSError,
        ValueError,
        TypeError,
        KeyError,
        RecursionError,
        OverflowError,
        StopIteration,
    ):
        return None
