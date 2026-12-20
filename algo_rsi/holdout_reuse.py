"""Count recorded independent evaluations without reopening their datasets."""

import re
from itertools import chain

ID = re.compile(r"[a-f0-9]{32}")


def _files(roots):
    for root in roots:
        try:
            if root.is_symlink() or not root.is_dir():
                continue
            for folder in root.iterdir():
                if ID.fullmatch(folder.name) and not folder.is_symlink():
                    yield folder / "record.json"
        except OSError:
            continue


def project_review(record):
    outcome = record.get("testReport")
    if isinstance(outcome, dict) and type(outcome.get("passed")) is bool:
        return record["id"], record.get("testHash")


def upload_review(record):
    outcome = record.get("generalization")
    if (
        isinstance(outcome, dict)
        and type(outcome.get("passed")) is bool
        and (
            (type(outcome.get("count")) is int and outcome["count"] > 0)
            or (record.get("frozen") and outcome.get("reason") == "failed")
        )
    ):
        return record["id"], record.get("testSha256")


class Usage:
    """Keep only IDs, test digests and file revisions for the latest scan."""

    def __init__(self, roots, scope, summary, extras=()):
        self.roots = roots
        self.scope = scope
        self.summary = summary
        self.extras = extras
        self.cached = {}

    def count(self, fingerprint):
        if not fingerprint:
            return None
        previous, current = self.cached, {}
        matches = set()
        records = ((path, self.summary) for path in _files(self.roots))
        for path, summarize in chain(records, self.extras):
            try:
                if path.is_symlink() or path.parent.is_symlink():
                    continue
                stat = path.stat()
                revision = (stat.st_dev, stat.st_ino, stat.st_mtime_ns, stat.st_size)
                cached = previous.get(path)
                result = (
                    cached[1] if cached and cached[0] == revision else summarize(path)
                )
                current[path] = (revision, result)
                if result and result[1] == fingerprint:
                    matches.add(result[0])
            except (
                OSError,
                ValueError,
                TypeError,
                KeyError,
                RecursionError,
                OverflowError,
            ):
                continue
        self.cached = current
        return {"count": len(matches), "scope": self.scope}
