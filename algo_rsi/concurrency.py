"""Workbench-wide limits. Slot owners can be independent OpenEvolve processes."""

import fcntl
from contextlib import contextmanager
from pathlib import Path
from time import sleep

from algo_rsi.experiment.records import load, lock, save

DEFAULTS = {"experiments": 2, "proposals": 4, "solves": 2}
MAXIMUM = {"experiments": 8, "proposals": 16, "solves": 8}


def validate(values):
    if (
        not isinstance(values, dict)
        or values.keys() != DEFAULTS.keys()
        or any(
            type(values[k]) is not int or not 1 <= values[k] <= cap
            for k, cap in MAXIMUM.items()
        )
    ):
        raise ValueError("请按范围填写三个并发上限，均须为正整数")
    return values


def read(root):
    data = load(root / "limits.json")
    return DEFAULTS.copy() if data is None else validate(data)


def _guard(root):
    root.mkdir(mode=0o700, exist_ok=True, parents=True)
    if root.is_symlink():
        raise ValueError("并发设置目录不可用")
    path = root / "gate"
    path.touch(exist_ok=True)
    return lock(path)


def update(root, values):
    validate(values)
    with _guard(root):
        save(root / "limits.json", values)
    return values


def _acquire(root, kind):
    # Serialize admission only. Each worker retains a kernel lock for the
    # duration of its own operation, automatically released even on process exit.
    with _guard(root):
        cap = read(root)[kind]
        used = 0
        free = None
        for i in range(MAXIMUM[kind]):
            path = root / f"{kind}-{i}"
            if not path.exists():
                free = free or path
                continue
            with path.open("rb") as handle:
                try:
                    fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    free = free or path
                except BlockingIOError:
                    used += 1
                    if used >= cap:
                        return None
        # Count even high-numbered owners after lowering a live cap.
        handle = free.open("ab")
        try:
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
            return handle
        except OSError:
            handle.close()
            raise


@contextmanager
def slot(root, kind, *, cancelled=None):
    if root is None:
        yield True
        return
    while not (cancelled and cancelled()):
        handle = _acquire(Path(root), kind)
        if handle is not None:
            with handle:
                yield True
            return
        sleep(0.05)
    yield False
