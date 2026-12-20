"""Cooperative cancellation at the host's existing subprocess polling points."""

from contextlib import contextmanager
from contextvars import ContextVar
from pathlib import Path

_marker = ContextVar("project_stop", default=None)


class Stopped(Exception):
    """The user stopped this experiment while its child process was running."""


@contextmanager
def watch(grant):
    folder = grant.get("journal")
    token = _marker.set(Path(folder) / "stop.request" if folder else None)
    try:
        yield
    finally:
        _marker.reset(token)


def requested():
    marker = _marker.get()
    return marker is not None and marker.exists()


def check():
    if requested():
        raise Stopped()


def inherit(fn):
    """Propagate just this experiment's marker into a batch's case threads."""
    marker = _marker.get()

    def run(*args):
        token = _marker.set(marker)
        try:
            check()
            return fn(*args)
        finally:
            _marker.reset(token)

    return run
