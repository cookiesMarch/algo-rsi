"""Bootstrap for one sandboxed project role. Never import the host application here."""

import csv
import importlib
import io
import json
import os
import random
import resource
import sys
from pathlib import Path


def _unique(pairs):
    value = dict(pairs)
    if len(value) != len(pairs):
        raise ValueError
    return value


def _data(kind: str, text: str) -> object:
    text = text.removeprefix("\ufeff")
    if kind == ".json":
        value = json.loads(text, object_pairs_hook=_unique)
        json.dumps(value, allow_nan=False, ensure_ascii=False).encode()
        return value
    reader = csv.DictReader(io.StringIO(text, newline=""), strict=True)
    keys = reader.fieldnames
    if not keys or not all(key.strip() for key in keys) or len(keys) != len(set(keys)):
        raise ValueError
    rows = []
    for row in reader:
        if None in row or None in row.values():
            raise ValueError
        rows.append(row)
    if not rows:
        raise ValueError
    return rows


def _load(target: str, dependency_site: str):
    name, function = target.split(":")
    path = Path(name)
    parts = path.with_suffix("").parts
    if parts[-1] == "__init__" and len(parts) > 1:
        parts = parts[:-1]
    # Standard library first, then project sources and any approved wheels.
    root = Path.cwd()
    sys.path.extend([str(root), str(root / "src"), str(root / path.parent)])
    if dependency_site:
        sys.path.append(dependency_site)
    module = importlib.import_module(".".join(parts))
    if Path(module.__file__) != Path.cwd() / path:
        raise ValueError
    return getattr(module, function)


def main() -> None:
    target, kind, dependency_site, seed, cpu_seconds, release = sys.argv[1:]
    if release:
        # NumPy and ctypes query uname at import. Keep hostname and the rest
        # of the host sysctls denied; expose only the wheel platform and ABI.
        os.uname = lambda: os.uname_result(("Darwin", "", release, "", "arm64"))
    for key, limit in (
        (resource.RLIMIT_CORE, 0),
        (resource.RLIMIT_FSIZE, 0),
        (resource.RLIMIT_NOFILE, 32),
        (resource.RLIMIT_CPU, int(cpu_seconds)),
    ):
        resource.setrlimit(key, (limit, limit))
    random.seed(int(seed))
    wire = sys.stdout.buffer
    sys.stdout = sys.stderr

    def send(kind, value):
        line = json.dumps(
            [kind, value], allow_nan=False, ensure_ascii=False, separators=(",", ":")
        )
        wire.write(line.encode() + b"\n")
        wire.flush()

    def run(payload):
        send("run", payload)
        return json.loads(sys.stdin.buffer.readline())

    request = json.loads(sys.stdin.buffer.readline())
    if kind:
        try:
            data = _data(kind, request)
        except (ValueError, csv.Error, RecursionError, OverflowError):
            sys.exit(2)
        result = _load(target, dependency_site)(run, data)
    else:
        result = _load(target, dependency_site)(request)
    send("result", result)


if __name__ == "__main__":
    main()
