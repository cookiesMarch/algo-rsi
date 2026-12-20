"""Observe OpenEvolve's own process pool, including out-of-order completion.

0.4.1 exposes neither the iteration number to its LLM client nor a callback
for every result (failed proposals do not enter the database). Bind the
iteration at submit and observe actual consumption at Future.result().
The controller alone decides when a result is ready and which slot to refill.
"""

import asyncio
from copy import copy
from pathlib import Path
from time import monotonic, sleep

from algo_rsi.custom.audit import check_elapsed
from algo_rsi.engine import BLOCKING_ERRORS
from algo_rsi.experiment.records import digest, lock

from . import environment, gh_native, history, quality, scope, worker
from .scope import check

_grant: Path | None = None


def grant_path(folder: Path) -> Path:
    if _grant is None:
        return folder / "grant.json"
    check(_grant.parent.parent == folder)
    return _grant


def _execute(grant, function, arguments):
    global _grant
    check(_grant is None and grant.parent.name == f"P{arguments[0]:02d}")
    # Native prefetch can exceed the number of workers. A prefetched task
    # must not reach the provider until authorized against current history.
    while not grant.is_file():
        if (
            not grant.parent.parent.is_dir()
            or (grant.parent.parent / "closed").exists()
        ):
            raise RuntimeError("Experiment closed")
        sleep(0.01)
    _grant = grant
    try:
        return function(*arguments)
    finally:
        (grant.parent / "returned").touch()
        _grant = None


def _request(trial, i):
    completed = sorted(
        (
            r
            for r in trial.record["events"]
            if r["phase"] == "finished" and r["commitOrder"] <= trial.search.completed
        ),
        key=lambda r: r["commitOrder"],
    )
    view = copy(trial)
    view.record = trial.record | {"events": completed}
    previous, files, start, prompt = view.request(i)
    start.update(dispatchedAfter=len(completed), seenCount=len(trial.seen))
    return view, (previous, files, start, prompt)


def _execution(receipt, elapsed, *, expired, valid):
    """Host monotonic timestamps, relative to the shared search origin."""
    trace = receipt.get("execution")
    check(isinstance(trace, dict))
    keys = ["modelStart", "modelEnd"]
    if "slotStart" in trace:
        check(receipt["status"] == "ok")
        keys.extend(("waitStart", "slotStart"))
        if "solveStart" in trace:
            keys.extend(("solveStart", "solveEnd"))
        else:
            check(not valid)
        keys.append("slotEnd")
    else:
        check(expired or receipt["status"] != "ok")
    check(trace.keys() == set(keys))
    lower = 0
    for key in keys:
        check_elapsed(trace[key], lower)
        lower = trace[key]
    check(elapsed >= lower)
    return trace


class Journal:
    def __init__(self, trial):
        self.trial = trial
        self.db = trial.search
        self.record = trial.record
        self.active = {}

    def commit(self, i, receipt, measured, elapsed, *, expired=False, cancelled=False):
        trial = self.trial
        previous, files, start, prompt = self.active[i]
        self.db.select(i)
        event = (
            trial.deadline_event(
                start,
                previous,
                prompt,
                receipt,
                self.record["elites"],
                cancelled=cancelled,
            )
            if expired
            else trial.process(start, previous, files, prompt, receipt, measured)
        )
        if (
            expired
            and not cancelled
            and trial.reason(self.db.completed, trial.elapsed) == "target"
        ):
            event.update(
                verdict="superseded", reason="另一候选已达标，保留在途回执，不参与选优"
            )
        if "solveSlots" in self.record and receipt is not None:
            event["execution"] = _execution(
                receipt,
                elapsed,
                expired=expired,
                valid=bool(measured and measured["valid"]),
            )
        self.db.committed(i)
        event.update(commitOrder=self.db.completed, elapsed=elapsed)
        trial.elapsed = elapsed
        if not trial.replay:
            # Linearize the target with the final dispatch check, before
            # exposing this result. A granted task is not yet a request.
            if trial.block:
                # Close only the provider boundary. Solves already running
                # must finish normally and keep their own receipts.
                with lock(trial.folder / "snapshot.json"):
                    (self.folder / "dispatch.closed").touch()
            elif not expired and trial.reason(self.db.completed, elapsed) == "target":
                self.seal_dispatch()
            self.record["events"][i - 1] = event
            self.record.update(best=trial.best, elites=event["elites"])
            history.store(trial.folder, self.record)
        del self.active[i]
        return event


class NativeJournal(Journal):
    def __init__(self, trial, engine, folder, clock):
        super().__init__(trial)
        self.engine = engine
        self.pool = engine.executor
        self.folder = folder
        self.clock = clock
        seconds = self.record["strategy"]["seconds"]
        self.deadline = clock + seconds if seconds else None
        self.error = self.current = self.stop = None
        self.submitted = 0
        self.identities = {}
        self.lane = None

    def submit(self, function, *args):
        # 0.4.1 otherwise logs and swallows submission failures.
        try:
            return self._submit(function, args)
        except Exception as exc:
            self.error = exc
            self.engine.request_shutdown()
            raise

    def _submit(self, function, args):
        i, snapshot, parent, refs = args
        check(i == self.submitted + 1)
        self.identities[i] = (parent, snapshot["sampling_island"], refs)
        grant = self.folder / f"P{i:02d}" / "grant.json"
        future = self.pool.submit(_execute, grant, function, args)
        self.submitted = i
        # Forward the native future's readiness and cancellation unchanged.
        return _Observed(future, self, i)

    def authorize(self, i, db):
        check(
            self.identities.pop(i)
            == (
                db.parent.id,
                db.island_for(i),
                [p.id for _, p in db.references],
            )
        )

    def consume(self, i, result):
        self.flush()
        # Timestamp the ready result once. Receipt validation and persistence
        # may cross the deadline and must not change the admission decision.
        received = monotonic()
        if self.deadline is not None and received >= self.deadline:
            self.engine.request_shutdown()
            return
        self.db.select(i)
        _previous, files, start, prompt = self.active[i]
        path = self.folder / start["id"]
        if (path / "unsent.json").exists() or (path / "nativeCutoff.json").exists():
            self.stop = "manual" if (path / "unsent.json").exists() else "time"
            check(i == len(self.record["events"]))
            self.record["events"].pop()
            del self.active[i]
            return
        if (path / "cancelled.json").exists():
            check((self.trial.folder / "stop.request").exists())
            self.stop = "manual"
            result.child_program_dict = None
            receipt = (
                history.raw(path, "receipt.json")
                if (path / "receipt.json").exists()
                else None
            )
            self.commit(
                i, receipt, None, received - self.clock, expired=True, cancelled=True
            )
            return
        if (path / "nativeUnavailable.json").exists():
            raise gh_native.RunnerUnavailable("GH1000 专用隔离运行环境已中断")
        receipt = history.raw(path, "receipt.json")
        self.trial.check_receipt(start, prompt, receipt)
        measured = None
        if receipt["status"] == "ok":
            measured = history.raw(path, "evaluation.json")
            # Two simultaneous requests can independently produce the same code.
            child = scope.apply(files, self.trial.cfg, receipt["response"]["changes"])
            if worker.signature(child, self.trial.cfg) in self.trial.seen:
                result.child_program_dict = None
                result.error = "duplicate"
        self.current = (i, receipt, measured, received - self.clock)

    def flush(self):
        # Called after native add/migration, before the next sample or result.
        if self.current is None:
            return
        args, self.current = self.current, None
        try:
            self.commit(*args)
        except Exception as exc:
            self.error = exc
            self.engine.request_shutdown()
            raise

    def check_budget(self):
        trial = self.trial
        now = monotonic()
        reason = trial.reason(self.db.completed, now - self.clock)
        if trial.block or reason in ("target", "time"):
            return reason
        if (trial.folder / "stop.request").exists():
            return "manual"
        if self.stop:
            return self.stop
        if not self.active:
            return reason
        return None

    def allow(self, admit, reserved):
        i = len(self.record["events"]) + 1
        strategy = self.record["strategy"]
        pending = len(self.active)
        if i > self.submitted:
            check(pending or i > self.record["limit"], "原生控制器未能派发候选")
            return
        if pending >= self.db.workers or (pending and self.lane):
            return
        for assigned in self.active:
            path = self.folder / f"P{assigned:02d}"
            if (path / "receipt.json").is_file() and history.raw(path, "receipt.json")[
                "status"
            ] in BLOCKING_ERRORS:
                return
        if pending:
            if self.trial.valid + pending >= strategy["iterations"] or (
                strategy["patience"]
                and self.trial.stale + pending >= strategy["patience"]
            ):
                return
            # Stop/cutoff can only leave an unsent suffix, never a hole.
            if not (self.folder / f"P{i - 1:02d}" / "started.json").exists():
                return
        if self.deadline:
            remaining = self.deadline - monotonic()
            if self.trial.native and remaining <= worker.NATIVE_RESERVE + 1:
                return
            # Each free numeric worker has its own solve slot. A legacy
            # single slot must still reserve time for the previous solve.
            waves = pending // self.record.get("solveSlots", 1) + 1
            if (
                environment.long_task(self.trial.cfg)
                and remaining < environment.turn_seconds(self.trial.cfg) * waves
            ):
                return
        view, turn = _request(self.trial, i)
        previous, _, start, prompt = turn
        if not admit(start):
            self.stop = "manual"
            return
        self.active[i] = turn
        self.record["events"].append(start)
        history.store(self.trial.folder, self.record)
        view.publish_grant(
            i,
            self,
            self.folder / start["id"],
            start,
            previous,
            prompt,
            reserved,
            self.deadline,
            self.lane,
        )

    def seal_dispatch(self):
        with lock(self.trial.folder / "snapshot.json"):
            (self.folder / "closed").touch()

    async def close(self, error):
        trial = self.trial
        self.engine.request_shutdown()
        # Stop admission first. An already-started CLI owns a separate process
        # group; let its bounded request unwind before disposing of the pool.
        self.seal_dispatch()
        for previous, _, start, prompt in self.active.values():
            path = self.folder / start["id"]
            until = monotonic() + 92
            while (
                (path / "started.json").exists()
                and not (path / "receipt.json").exists()
                and not (path / "returned").exists()
                and monotonic() < until
            ):
                await asyncio.sleep(0.025)
        # An evaluation that already owns the timed slot must be allowed
        # to reap its own sandbox. No new evaluation can enter after closed.
        for i in self.active:
            grant = self.folder / f"P{i:02d}" / "grant.json"
            if grant.exists():
                await asyncio.to_thread(_drain_solver, grant)
        self.engine.executor = self.pool
        if self.active:
            self.engine.stop()
        for i in list(self.active):
            previous, _, start, prompt = self.active[i]
            path = self.folder / start["id"]
            if not (path / "started.json").is_file():
                self.record["events"] = self.record["events"][: i - 1]
                break
            if error is not None:
                trial.record_interruption(
                    path, start, previous, prompt, self.clock, error
                )
            else:
                check(
                    (self.deadline and monotonic() >= self.deadline)
                    or trial.reason(self.db.completed, trial.elapsed) == "target"
                )
                receipt = (
                    history.raw(path, "receipt.json")
                    if (path / "receipt.json").exists()
                    else None
                )
                self.commit(i, receipt, None, monotonic() - self.clock, expired=True)
        history.store(trial.folder, self.record)


def _drain_solver(grant):
    with lock(grant):
        pass


class _Observed:
    def __init__(self, future, journal, i):
        self.done, self.cancel = future.done, future.cancel
        self.future, self.journal, self.i = future, journal, i

    def result(self, timeout=None):
        try:
            result = self.future.result(timeout)
            self.journal.consume(self.i, result)
            if self.journal.engine.shutdown_event.is_set():
                result.child_program_dict = None
            return result
        except Exception as exc:
            self.journal.error = exc
            self.journal.engine.request_shutdown()
            raise


async def run(trial, engine, folder, reserved, clock, admit, lane):
    journal = NativeJournal(trial, engine, folder, clock)
    journal.lane = lane
    cfg = trial.record["strategy"]
    target = cfg["target"]
    if target is not None and trial.direction == "min":
        target = -target
    engine.config.early_stopping_patience = cfg["patience"] or None
    engine.config.early_stopping_metric = "combined_score"
    engine.config.convergence_threshold = 0
    (folder / "solve.lock").touch()
    engine.executor = journal
    trial.search.before_sample = journal.flush
    driver = asyncio.create_task(
        engine.run_evolution(
            start_iteration=1, max_iterations=trial.record["limit"], target_score=target
        )
    )
    error = None
    try:
        while True:
            await asyncio.sleep(0.01)
            journal.flush()
            if journal.error:
                raise journal.error
            if lane and lane.reserved:
                path = folder / f"P{len(trial.record['events']):02d}" / "receipt.json"
                if path.is_file():
                    lane.consume_receipt(path)
            reason = journal.check_budget()
            if driver.done():
                await driver
            if reason and (
                (
                    not journal.active
                    and (
                        reason != "time"
                        or not journal.deadline
                        or monotonic() >= journal.deadline
                    )
                )
                or reason == "target"
                or (journal.deadline and monotonic() >= journal.deadline)
            ):
                break
            if driver.done():
                check(
                    reason
                    and all(
                        not (folder / t[2]["id"] / "started.json").exists()
                        for t in journal.active.values()
                    )
                )
                if reason == "time":
                    while monotonic() < journal.deadline:
                        if (trial.folder / "stop.request").exists():
                            reason = "manual"
                            break
                        await asyncio.sleep(
                            min(0.1, max(0, journal.deadline - monotonic()))
                        )
                break
            if not reason:
                if lane and not journal.active and not lane.reserved:
                    await lane.reserve()
                journal.allow(admit, reserved)
        trial.elapsed = monotonic() - clock
        return trial.block or reason
    except BaseException as exc:
        error = exc
        raise
    finally:
        engine.request_shutdown()
        try:
            await driver
        finally:
            await journal.close(error)


def replay(trial, requested):
    """Rebuild native prefetch slots and the actual admission/commit timeline."""
    journal = Journal(trial)
    record = trial.record
    rows = record["events"]
    db = trial.search
    next_slot = 1
    pending = [0] * len(db.islands)

    def sample(island):
        nonlocal next_slot
        if next_slot <= len(rows):
            if db.island_selector is not None:
                island = db.choose_island(next_slot, tuple(pending))
            db.sample_from_island(island, quality.POLICY["referenceLimit"])
            pending[island] += 1
            next_slot += 1

    for slot in range(1, min(db.window, len(rows)) + 1):
        sample(db.island_for(slot))
    submitted = 0
    for order, event in enumerate(sorted(rows, key=lambda r: r["commitOrder"]), 1):
        check(event["commitOrder"] == order)
        while submitted < len(rows) and rows[submitted]["dispatchedAfter"] == order - 1:
            i = submitted + 1
            check(i < next_slot and len(journal.active) < db.workers)
            check(not trial.reason(submitted, trial.elapsed))
            _, turn = _request(trial, i)
            start = turn[2]
            start["at"] = rows[submitted]["at"]
            check(
                record["createdAt"]
                <= start["at"]
                <= (requested or record["decisionAt"])
            )
            journal.active[i] = turn
            submitted += 1
        i = int(event["id"][1:])
        check(i in journal.active and rows[i - 1] is event)
        receipt = history.select(trial.folder, record, event["id"])["receipt"]
        cancelled = event["verdict"] == "cancelled"
        expired = cancelled or event["verdict"] in ("deadline", "superseded")
        if cancelled:
            check(requested)
        elif event["verdict"] == "superseded":
            check(trial.reason(db.completed, trial.elapsed) == "target")
        elif expired:
            check(
                record["strategy"]["seconds"]
                and event["elapsed"] >= record["strategy"]["seconds"]
            )
        elif record["strategy"]["seconds"]:
            check(event["elapsed"] < record["strategy"]["seconds"])
        check_elapsed(event["elapsed"], trial.elapsed)
        rebuilt = journal.commit(
            i,
            receipt,
            event.get("evaluation"),
            event["elapsed"],
            expired=expired,
            cancelled=cancelled,
        )
        check(digest(rebuilt) == digest(event))
        island = db.island_for(i)
        pending[island] -= 1
        sample(island)
    check(not journal.active and submitted == len(rows))
    if "solveSlots" in record:
        spans = sorted(
            (trace["slotStart"], trace["slotEnd"])
            for row in rows
            if "slotStart" in (trace := row.get("execution", {}))
        )
        ends = sorted(end for _, end in spans)
        for end, (start, _) in zip(ends, spans[record["solveSlots"] :]):
            check(end <= start, "求解并发超过冻结的资源上限")
