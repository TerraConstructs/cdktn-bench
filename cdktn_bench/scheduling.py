"""Opt-in trial scheduling: resets off the container slot, and an account pool.

Upstream holds one ``-n`` slot from container start to the end of the account
reset, and runs each task on the one account its ``scenario_id`` names. Two
environment variables change that; with both unset ``CdktnBenchJob`` installs
``CdktnTrialQueue`` and nothing here runs:

- ``CDKTN_BENCH_RESET_SLOTS=<n>``: a trial gives its ``-n`` slot back when its
  container is gone, and its reset takes one of ``n`` reset slots instead.
- ``CDKTN_BENCH_ACCOUNT_POOL=<scenario>,...``: a mutating trial runs on any idle
  account of the list instead of its task's own.

What stays comparable, and the operator's view: See docs/runner.md#scheduling.
"""

from __future__ import annotations

import asyncio
import contextlib
import os
from collections import deque
from collections.abc import AsyncIterator, Iterable
from typing import Any

from aws_bench.dataset.task_config import ConcurrencyMode
from aws_bench.exceptions import AccountContaminatedError
from aws_bench.task.queue import _ScenarioAdmissionGate
from aws_bench.task.trial_config import AwsBenchTrialConfig
from harbor.models.trial.result import TrialResult

from cdktn_bench.queue import CdktnTrialQueue

__all__ = [
    "ACCOUNT_POOL_ENV",
    "BINDING_FIELDS",
    "RESET_SLOTS_ENV",
    "AccountPool",
    "ScheduledTrialQueue",
    "account_pool_from_env",
    "rebind",
    "reset_slots_from_env",
]

RESET_SLOTS_ENV = "CDKTN_BENCH_RESET_SLOTS"
ACCOUNT_POOL_ENV = "CDKTN_BENCH_ACCOUNT_POOL"

# Everything on a trial config that names the account it runs on.
# test_scheduling.py fails when upstream adds a field this does not classify.
BINDING_FIELDS = ("scenario", "scenario_id", "account_mapping", "regions", "exports")


def reset_slots_from_env() -> int | None:
    raw = os.environ.get(RESET_SLOTS_ENV, "").strip()
    if not raw:
        return None
    if not raw.isdecimal() or int(raw) < 1:
        raise ValueError(f"{RESET_SLOTS_ENV} must be an integer >= 1, got {raw!r}")
    return int(raw)


def account_pool_from_env() -> list[str]:
    names = [n.strip() for n in os.environ.get(ACCOUNT_POOL_ENV, "").split(",") if n.strip()]
    if len(set(names)) != len(names):
        raise ValueError(f"{ACCOUNT_POOL_ENV} names a scenario twice: {names}")
    return names


def rebind(
    trial_config: AwsBenchTrialConfig, account: AwsBenchTrialConfig
) -> AwsBenchTrialConfig:
    """``trial_config`` on ``account``'s account; every other field is kept."""
    update: dict[str, Any] = {name: getattr(account, name) for name in BINDING_FIELDS}
    # Two trials on one account must not share the dict a trial seeds from.
    update["exports"] = {tag: dict(values) for tag, values in account.exports.items()}
    return trial_config.model_copy(update=update)


class AccountPool:
    """Lends each account to one trial at a time.

    ``unrestored`` is the queue's live set of scenario ids whose last reset has
    not succeeded. Such an account is set aside while any other is idle or can
    still come back clean. Once none can, it is lent again, so the remaining
    trials void and re-run its reset, as they do on a fixed shard, instead of
    waiting forever.
    """

    def __init__(self, accounts: Iterable[AwsBenchTrialConfig], unrestored: set[str]) -> None:
        self._idle = deque(accounts)
        if not self._idle:
            raise ValueError("an account pool needs at least one account")
        self._unrestored = unrestored
        self._set_aside: deque[AwsBenchTrialConfig] = deque()
        self._lent_clean = 0
        self._cond = asyncio.Condition()

    @contextlib.asynccontextmanager
    async def lend(self) -> AsyncIterator[AwsBenchTrialConfig]:
        async with self._cond:
            await self._cond.wait_for(
                lambda: self._idle or (self._set_aside and not self._lent_clean)
            )
            clean = bool(self._idle)
            account = (self._idle if clean else self._set_aside).popleft()
            self._lent_clean += clean
        try:
            yield account
        finally:
            async with self._cond:
                self._lent_clean -= clean
                restored = account.scenario_id not in self._unrestored
                (self._idle if restored else self._set_aside).append(account)
                self._cond.notify_all()


class _ContainerSlot:
    """One trial's hold on the ``-n`` semaphore; both operations are idempotent."""

    def __init__(self, semaphore: asyncio.Semaphore) -> None:
        self._semaphore = semaphore
        self._held = False

    async def take(self) -> None:
        if not self._held:
            await self._semaphore.acquire()
            self._held = True

    def give_back(self) -> None:
        if self._held:
            self._held = False
            self._semaphore.release()


class ScheduledTrialQueue(CdktnTrialQueue):
    """``CdktnTrialQueue`` with resets off the slot, an account pool, or both.

    Upstream's rule that one mutating trial has an account to itself until its
    reset ends is kept: by the scenario gate, or by the pool's lend. The retry
    loop is inherited; ``trial_factory`` is this queue, so each attempt takes a
    slot before its container exists.

    It adds one refusal. A reset that RAISED leaves the account without
    upstream's contamination flag, so an account whose reset has not succeeded
    in this process is refused here, with the exception the flag produces.
    """

    def __init__(self, *args, reset_slots: int | None = None, **kwargs) -> None:
        super().__init__(*args, **kwargs)
        self._reset_semaphore = asyncio.Semaphore(reset_slots) if reset_slots else None
        self._pool: AccountPool | None = None
        self._unrestored: set[str] = set()
        self._slots: dict[str, _ContainerSlot] = {}
        self._build_trial = self.trial_factory.create
        self.trial_factory = self  # type: ignore[assignment]

    def use_pool(self, accounts: Iterable[AwsBenchTrialConfig]) -> None:
        self._pool = AccountPool(accounts, self._unrestored)

    async def _run_trial(self, trial_config: AwsBenchTrialConfig) -> TrialResult:
        if self._pool is not None and trial_config.concurrency_mode is ConcurrencyMode.MUTATING:
            async with self._pool.lend() as account:
                return await self._run_admitted(rebind(trial_config, account))
        gate = self._gates.setdefault(trial_config.scenario_id, _ScenarioAdmissionGate())
        async with gate.hold(trial_config.concurrency_mode):
            return await self._run_admitted(trial_config)

    async def _run_admitted(self, trial_config: AwsBenchTrialConfig) -> TrialResult:
        slot = self._slots[trial_config.trial_name] = _ContainerSlot(self._semaphore)
        try:
            return await self._execute_trial_with_retries(trial_config)
        finally:
            slot.give_back()
            del self._slots[trial_config.trial_name]

    async def create(self, trial_config: AwsBenchTrialConfig):
        """The retry loop's factory call: take a slot, then build the trial."""
        slot = self._slots[trial_config.trial_name]
        await slot.take()
        trial = await self._build_trial(trial_config)
        if trial_config.concurrency_mode is not ConcurrencyMode.MUTATING:
            return trial

        scenario_id = trial_config.scenario_id
        if scenario_id in self._unrestored:

            async def refuse() -> None:
                raise AccountContaminatedError(
                    account_ids=list(trial_config.account_mapping.values()),
                    scenario_id=scenario_id,
                )

            trial._prepare = refuse
        # Dirty from here: a trial that dies before its reset leaves it so.
        self._unrestored.add(scenario_id)

        reset = trial._reset_scenario_account

        async def scheduled_reset() -> None:
            if self._reset_semaphore is None:
                await reset()
            else:
                slot.give_back()
                async with self._reset_semaphore:
                    await reset()
            if trial.account_restored:
                self._unrestored.discard(scenario_id)

        trial._reset_scenario_account = scheduled_reset
        return trial
