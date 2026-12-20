"""Optional trusted-host coordination for two independently authorized trials."""

import asyncio
import fcntl
import json
import tempfile
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from time import monotonic, sleep
from typing import TYPE_CHECKING

from algo_rsi.engine import BLOCKING_ERRORS

from . import timed
from .scope import check

if TYPE_CHECKING:
    from .search import Trial


@dataclass(frozen=True)
class Channel:
    trial: "Trial"
    admit: Callable[[dict], bool]
    finish: Callable[[], str | None]


class PartnerBlocked(RuntimeError):
    """The other lane received a blocking provider verdict."""


@dataclass
class _Lane:
    shared: "_Slots"
    reserved: bool = False
    drained: bool = False

    @property
    def evaluation(self) -> Path:
        return self.shared.evaluation

    async def reserve(self) -> None:
        await self.shared.proposal.acquire()
        self.reserved = True
        if self.shared.failed or self.shared.block:
            self.release()
            self._check_partner()

    def _check_partner(self) -> None:
        if self.shared.failed:
            raise RuntimeError("另一通道中断，流水线已停止")
        if self.shared.block:
            raise PartnerBlocked(self.shared.block)

    def release(self) -> None:
        if self.reserved:
            self.reserved = False
            self.shared.proposal.release()

    async def release_on_receipt(self, path: Path) -> None:
        while not path.is_file():
            await asyncio.sleep(0.02)
        self.consume_receipt(path)

    def consume_receipt(self, path: Path) -> None:
        if self.reserved:
            status = json.loads(path.read_bytes())["status"]
            if status in BLOCKING_ERRORS:
                self.shared.block = status
            self.release()

    def drain(self, *, failed: bool = False) -> None:
        self.shared.failed |= failed
        self.release()
        if not self.drained:
            self.drained = True
            self.shared.outstanding -= 1
            if not self.shared.outstanding:
                self.shared.drained.set()

    async def wait_drained(self, *, own_block: str | None) -> None:
        await self.shared.drained.wait()
        if not own_block:
            self._check_partner()


class _Slots:
    def __init__(self, evaluation: Path) -> None:
        self.evaluation = evaluation
        self.proposal = asyncio.Lock()
        self.drained = asyncio.Event()
        self.outstanding = 2
        self.failed = False
        self.block = None


async def run(left: Channel, right: Channel) -> tuple[BaseException | None, ...]:
    """Run two fresh trials. Authorization and creation belong to the trusted caller."""
    trials = [left.trial, right.trial]
    check(
        all(trial.record["strategy"]["seconds"] == 0 for trial in trials),
        "双通道流水线要求关闭实验时长上限",
    )
    check(
        trials[0].folder.resolve() != trials[1].folder.resolve(),
        "两条通道必须使用独立实验目录",
    )
    check(
        trials[0].record["mode"] == trials[1].record["mode"],
        "同一流水线不能混用模型供应商",
    )
    for trial in trials:
        record = trial.record
        check(
            not trial.replay
            and record["mode"] in ("codex", "qoder")
            and "modelPolicy" in record
            and record["status"] == "running"
            and not record["events"]
            and "initial" not in record
            and "study" not in record
            and not trial.native
            and not timed.matches(trial.files, trial.cfg)
            and "environment" not in trial.cfg,
            "流水线仅支持两份独立授权的普通标准库项目",
        )

    with tempfile.TemporaryDirectory(prefix="rsi-pipeline-") as directory:
        evaluation = Path(directory) / "evaluation.lock"
        evaluation.touch(mode=0o600)
        slots = _Slots(evaluation)

        async def execute(channel):
            lane = _Lane(slots)
            terminal = False
            finished = False

            def finish():
                nonlocal finished
                finished = True
                return channel.finish()

            try:
                await channel.trial.run(channel.admit, finish, _lane=lane)
                terminal = True
            except PartnerBlocked as blocked:
                channel.trial.interrupt_pipeline(partner_block=str(blocked))
                terminal = True
                return blocked
            finally:
                lane.drain(failed=not terminal)
                if not terminal:
                    channel.trial.interrupt_pipeline()
                if not finished:
                    finish()

        return tuple(
            await asyncio.gather(execute(left), execute(right), return_exceptions=True)
        )


@contextmanager
def evaluation_slot(path: str | Path, deadline: float) -> Iterator[None]:
    """A stale lease marks a killed worker and prevents another evaluation."""
    with Path(path).open("r+b", buffering=0) as lock:
        while True:
            if monotonic() >= deadline:
                raise TimeoutError("评测槽等待超时")
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                sleep(0.02)
        if lock.read():
            raise RuntimeError("前一评测异常中断，已关闭评测槽")
        lock.write(b"active")
        yield
        lock.truncate(0)
