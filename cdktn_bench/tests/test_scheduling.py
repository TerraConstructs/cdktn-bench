"""Resets off the container slot, and the account pool, on a virtual clock.

The trials are upstream's own ``run()`` over a faked container phase and a faked
reset pass, so what is under test is the real order: container, then container
gone, then reset, then the account is free. No AWS call, no Docker.
"""

from __future__ import annotations

import asyncio
import logging
from collections import defaultdict
from itertools import pairwise
from pathlib import Path
from types import SimpleNamespace

import pytest
from aws_bench.dataset.exceptions import ScenarioReferenceError
from aws_bench.dataset.task_config import ConcurrencyMode
from aws_bench.scenario.locator import ScenarioConfig
from aws_bench.task.aws_trial import AwsBenchSingleStepTrial
from aws_bench.task.trial_config import AwsBenchTrialConfig
from harbor.models.job.config import RetryConfig
from harbor.models.trial.config import TrialConfig

from cdktn_bench import job as job_module
from cdktn_bench.job import CdktnBenchJob
from cdktn_bench.queue import CdktnTrialQueue
from cdktn_bench.scheduling import (
    ACCOUNT_POOL_ENV,
    BINDING_FIELDS,
    RESET_SLOTS_ENV,
    ScheduledTrialQueue,
    account_pool_from_env,
    rebind,
    reset_slots_from_env,
)
from cdktn_bench.tests.conftest import SINGLESTEP_TASK_DIR, make_trial_config
from cdktn_bench.trial import RESET_RAISED, TransientResetRetryMixin

CONTAINER_S = 10
RESET_S = 30
MUTATING, READ_ONLY = ConcurrencyMode.MUTATING, ConcurrencyMode.READ_ONLY
RAISED = (RESET_RAISED, "BuildError: container build failed")


class _VirtualLoop(asyncio.SelectorEventLoop):
    """Jumps to the next timer instead of waiting for it; with no timer left,
    nothing can ever wake a waiting trial, so it fails rather than hangs."""

    now = 0.0

    def time(self) -> float:
        return self.now

    def _run_once(self) -> None:
        if not self._ready:
            assert self._scheduled, "deadlock: every trial is waiting"
            self.now = max(self.now, self._scheduled[0]._when)
        super()._run_once()


class _World:
    """Records every phase, and scripts which reset passes fail."""

    def __init__(self) -> None:
        self.containers: list[tuple[float, float, str, str]] = []
        self.resets: list[tuple[float, float, str]] = []
        self.voided: list[str] = []
        self.reset_failures: dict[str, list] = defaultdict(list)
        self.agent_failures: list[str] = []

    async def create(self, config: AwsBenchTrialConfig) -> _FakeTrial:
        return _FakeTrial(config, self)

    def wall(self) -> float:
        return max([end for _, end, *_ in self.containers + self.resets])

    def peak(self, spans) -> int:
        return max(sum(s <= t < e for s, e, *_ in spans) for t, *_ in spans)

    def accounts(self) -> dict[str, str]:
        return {name: account for _, _, account, name in self.containers}


class _FakeTrial(TransientResetRetryMixin, AwsBenchSingleStepTrial):
    result = None

    def __init__(self, config: AwsBenchTrialConfig, world: _World) -> None:
        self.config, self.world = config, world
        self.logger = logging.getLogger("cdktn-bench-test-scheduling")
        self.paths = SimpleNamespace(trial_dir=Path("/nonexistent/trial"))

    def _init_result(self) -> None:
        self.result = SimpleNamespace(exception_info=None)

    async def _emit(self, event) -> None: ...

    async def _prepare(self) -> None: ...

    async def _recover_outputs(self) -> None: ...

    async def _finalize(self) -> None: ...

    def _close_logger_handler(self) -> None: ...

    def _record_exception(self, exc: BaseException) -> None:
        self.result.exception_info = SimpleNamespace(exception_type=type(exc).__name__)
        if type(exc).__name__ == "AccountContaminatedError":
            self.world.voided.append(self.config.trial_name)

    async def _run(self) -> None:
        start = asyncio.get_running_loop().time()
        await asyncio.sleep(CONTAINER_S)
        end = asyncio.get_running_loop().time()
        self.world.containers.append(
            (start, end, self.config.scenario_id, self.config.trial_name)
        )
        if self.config.trial_name in self.world.agent_failures:
            self.world.agent_failures.remove(self.config.trial_name)
            raise OSError("agent failed")

    async def _attempt_scenario_reset(self, attempt: int):
        start = asyncio.get_running_loop().time()
        await asyncio.sleep(RESET_S)
        scenario_id = self.config.scenario_id
        self.world.resets.append((start, asyncio.get_running_loop().time(), scenario_id))
        failures = self.world.reset_failures[scenario_id]
        return failures.pop(0) if failures else None


def _config(name: str, scenario_id: str, mode: ConcurrencyMode = MUTATING) -> AwsBenchTrialConfig:
    return make_trial_config(
        SINGLESTEP_TASK_DIR, Path("/nonexistent"), trial_name=name
    ).model_copy(
        update={
            "scenario": ScenarioConfig(name=scenario_id, path=Path("scenarios") / scenario_id),
            "scenario_id": scenario_id,
            "account_mapping": {"PRIMARY": f"account-of-{scenario_id}"},
            "exports": {"PRIMARY": {"k": scenario_id}},
            "concurrency_mode": mode,
        }
    )


def _run(world, configs, *, n, reset_slots=None, pool=(), scheduled=True, retries=0):
    async def main():
        kwargs = {"n_concurrent": n, "retry_config": RetryConfig(max_retries=retries)}
        cls = ScheduledTrialQueue if scheduled else CdktnTrialQueue
        original, cls.trial_factory = cls.trial_factory, world
        try:
            if scheduled:
                queue = cls(**kwargs, reset_slots=reset_slots)
            else:
                queue = cls(**kwargs)
            queue._setup_hooks = lambda trial: None
            if pool:
                queue.use_pool([_config(f"pool-{name}", name) for name in pool])
            await asyncio.gather(*queue.submit_batch(configs))
        finally:
            cls.trial_factory = original
        return queue

    with asyncio.Runner(loop_factory=_VirtualLoop) as runner:
        return runner.run(main())


def _assert_no_account_overlap(world: _World) -> None:
    by_account = defaultdict(list)
    for start, end, account, *_ in world.containers + world.resets:
        by_account[account].append((start, end))
    for spans in by_account.values():
        spans.sort()
        assert all(a[1] <= b[0] for a, b in pairwise(spans))


# ── resets off the slot ──────────────────────────────────────────────────


def test_a_reset_holds_a_container_slot_unless_reset_slots_is_set() -> None:
    walls = {}
    for label, kwargs in {
        "today": {"scheduled": False},
        "off-slot": {"reset_slots": 2},
        "one-reset-slot": {"reset_slots": 1},
    }.items():
        world = _World()
        _run(world, [_config("a", "anchor-1"), _config("b", "anchor-2")], n=1, **kwargs)
        assert world.peak(world.containers) == 1
        walls[label] = world.wall()
    assert walls == {"today": 80, "off-slot": 50, "one-reset-slot": 70}


def test_an_account_is_not_reused_before_its_reset_ends() -> None:
    world = _World()
    _run(world, [_config(f"t{i}", "anchor-1") for i in range(3)], n=5, reset_slots=5)
    _assert_no_account_overlap(world)
    assert world.wall() == 3 * (CONTAINER_S + RESET_S)


def test_read_only_trials_co_run_and_never_reset() -> None:
    world = _World()
    _run(world, [_config(f"r{i}", "anchor", READ_ONLY) for i in range(4)], n=2, reset_slots=1)
    assert world.resets == []
    assert world.peak(world.containers) == 2
    assert world.wall() == 2 * CONTAINER_S


def test_a_trial_is_voided_on_an_account_whose_reset_raised() -> None:
    """A raised reset sets no upstream flag, so only this queue can refuse."""
    world = _World()
    world.reset_failures["anchor-1"] = [RAISED]
    _run(world, [_config(n, "anchor-1") for n in "abc"], n=5, reset_slots=5)
    assert world.voided == ["b"]
    assert [name for *_, name in world.containers] == ["a", "c"]
    assert len(world.resets) == 3


def test_a_retry_takes_a_slot_again_and_is_refused_on_an_unrestored_account() -> None:
    world = _World()
    world.agent_failures = ["a", "b"]
    world.reset_failures["anchor-1"] = [RAISED]
    configs = [_config("a", "anchor-1"), _config("b", "anchor-2"), _config("c", "anchor-3")]
    queue = _run(world, configs, n=1, reset_slots=3, retries=1)
    assert world.voided == ["a"]
    assert [name for *_, name in world.containers].count("b") == 2
    assert world.peak(world.containers) == 1
    assert queue._semaphore._value == 1


def test_cancellation_gives_the_slot_back_and_leaves_the_account_unrestored() -> None:
    world = _World()

    async def main():
        queue = ScheduledTrialQueue(n_concurrent=1, reset_slots=1)
        queue._build_trial, queue._setup_hooks = world.create, lambda trial: None
        task = asyncio.ensure_future(queue.submit(_config("a", "anchor-1")))
        await asyncio.sleep(CONTAINER_S / 2)
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
        return queue

    with asyncio.Runner(loop_factory=_VirtualLoop) as runner:
        queue = runner.run(main())
    assert queue._semaphore._value == 1
    assert queue._unrestored == {"anchor-1"}
    assert world.resets == []


# ── the account pool ─────────────────────────────────────────────────────


def test_the_pool_spreads_trials_bound_to_one_shard() -> None:
    world = _World()
    configs = [_config(f"t{i}", "anchor-1") for i in range(6)]
    _run(world, configs, n=5, reset_slots=5, pool=["anchor-1", "anchor-2", "anchor-3"])
    _assert_no_account_overlap(world)
    assert set(world.accounts().values()) == {"anchor-1", "anchor-2", "anchor-3"}
    assert world.wall() == 2 * (CONTAINER_S + RESET_S)
    # The planned configs are untouched: the binding is made on a copy.
    assert {c.scenario_id for c in configs} == {"anchor-1"}


def test_read_only_trials_stay_on_their_own_account() -> None:
    world = _World()
    configs = [_config("r", "anchor", READ_ONLY), _config("m", "anchor-1")]
    _run(world, configs, n=5, pool=["anchor-2"])
    assert world.accounts() == {"r": "anchor", "m": "anchor-2"}


def test_the_pool_sets_an_unrestored_account_aside() -> None:
    world = _World()
    world.reset_failures["anchor-1"] = [RAISED]
    configs = [_config(f"t{i}", "anchor-1") for i in range(6)]
    _run(world, configs, n=5, reset_slots=5, pool=["anchor-1", "anchor-2"])
    assert world.voided == []
    assert list(world.accounts().values()).count("anchor-1") == 1


def test_a_pool_with_no_clean_account_voids_instead_of_hanging() -> None:
    world = _World()
    for name in ("anchor-1", "anchor-2"):
        world.reset_failures[name] = [RAISED] * 10
    configs = [_config(f"t{i}", "anchor-1") for i in range(6)]
    _run(world, configs, n=5, reset_slots=5, pool=["anchor-1", "anchor-2"])
    assert len(world.containers) == 2
    assert len(world.voided) == 4


def test_rebind_moves_every_account_field_and_nothing_else() -> None:
    trial, account = _config("t", "anchor-1"), _config("other", "anchor-7")
    bound = rebind(trial, account)
    before, after = trial.model_dump(), bound.model_dump()
    # exports is excluded from the dump by upstream, so it is compared apart.
    assert {k for k in before if before[k] != after[k]} == {
        "scenario", "scenario_id", "account_mapping",
    }
    assert bound.exports == {"PRIMARY": {"k": "anchor-7"}}
    assert bound.exports["PRIMARY"] is not account.exports["PRIMARY"]


def test_every_upstream_trial_field_is_classified() -> None:
    """A new account-bearing field that rebind missed would run a trial with
    one account's credentials and another's exports."""
    own = set(AwsBenchTrialConfig.model_fields) - set(TrialConfig.model_fields)
    assert own == set(BINDING_FIELDS) | {"concurrency_mode", "verify_env"}


# ── the switches ─────────────────────────────────────────────────────────


@pytest.mark.parametrize("raw", ["0", "-1", "two", "1.5"])
def test_bad_reset_slots_are_refused(monkeypatch: pytest.MonkeyPatch, raw: str) -> None:
    monkeypatch.setenv(RESET_SLOTS_ENV, raw)
    with pytest.raises(ValueError, match=RESET_SLOTS_ENV):
        reset_slots_from_env()


def test_a_repeated_pool_account_is_refused(monkeypatch: pytest.MonkeyPatch) -> None:
    """Listed twice, one account would be lent to two mutating trials at once."""
    monkeypatch.setenv(ACCOUNT_POOL_ENV, "anchor-1, anchor-2,anchor-1")
    with pytest.raises(ValueError, match="twice"):
        account_pool_from_env()


@pytest.mark.parametrize(
    ("env", "expected"),
    [
        ({}, CdktnTrialQueue),
        ({RESET_SLOTS_ENV: "", ACCOUNT_POOL_ENV: ""}, CdktnTrialQueue),
        ({RESET_SLOTS_ENV: "9"}, ScheduledTrialQueue),
        ({ACCOUNT_POOL_ENV: "anchor-1"}, ScheduledTrialQueue),
    ],
)
def test_the_queue_is_todays_unless_a_switch_is_set(
    monkeypatch: pytest.MonkeyPatch, env: dict[str, str], expected: type
) -> None:
    for name in (RESET_SLOTS_ENV, ACCOUNT_POOL_ENV):
        monkeypatch.delenv(name, raising=False)
    for name, value in env.items():
        monkeypatch.setenv(name, value)

    def _fake_init(self, config, **kwargs):
        self.config = config
        self._trial_queue = SimpleNamespace(_hooks={})

    monkeypatch.setattr(job_module.AwsBenchJob, "__init__", _fake_init)
    job = CdktnBenchJob(SimpleNamespace(n_concurrent_trials=3, retry=None))
    assert type(job._trial_queue) is expected


# ── resolving the pool's accounts ────────────────────────────────────────


def _pool_job(monkeypatch: pytest.MonkeyPatch, *, regions=None) -> CdktnBenchJob:
    """A job whose tasks reference ``anchor`` (read-only) and ``anchor-1``."""
    names = ["anchor", "anchor-1", "anchor-2", "anchor-3"]

    def scenario(name):
        info = SimpleNamespace(
            account_tags=["PRIMARY"], regions=(regions or {}).get(name, ["us-east-1"])
        )
        return SimpleNamespace(name=name, manifest=SimpleNamespace(scenario=info))

    class _Dataset:
        async def get_scenarios(self):
            return {ScenarioConfig(name=n, path=Path("scenarios") / n): scenario(n) for n in names}

    class _AccountManager:
        def resolve_test_environment(self, env_name, required):
            return SimpleNamespace(
                resolved=set(required),
                mapping_for=lambda n: {"PRIMARY": f"account-of-{n}"} if n in required else {},
            )

    monkeypatch.setattr(job_module, "AccountManager", _AccountManager)
    monkeypatch.setattr(
        job_module,
        "collect_account_exports",
        lambda targets: {account: {"from": account} for account in targets},
    )
    template = make_trial_config(SINGLESTEP_TASK_DIR, Path("/nonexistent"))
    job = object.__new__(CdktnBenchJob)
    job._id = template.job_id
    job.config = SimpleNamespace(
        dataset=_Dataset(),
        env_name="env",
        test_environment=None,
        jobs_dir=Path("/nonexistent"),
        job_name="job",
        agents=[template.agent],
        environment=template.environment,
        verifier=template.verifier,
        artifacts=[],
        extra_instruction_paths=[],
        verify=True,
        timeout_multiplier=1.0,
        agent_timeout_multiplier=None,
        verifier_timeout_multiplier=None,
        agent_setup_timeout_multiplier=None,
        environment_build_timeout_multiplier=None,
    )
    job._task_pairs = [(template.task, None)]
    job._trial_configs = [_config("r", "anchor", READ_ONLY), _config("m", "anchor-1")]
    job._trial_queue = ScheduledTrialQueue(n_concurrent=1)
    return job


def test_the_pool_binds_and_verifies_accounts_no_task_references(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    job = _pool_job(monkeypatch)
    asyncio.run(job._install_account_pool(["anchor-2", "anchor-3"]))
    # Pre-run verification covers what can run, not the unused home shard.
    assert [s.name for s in job.run_scenarios] == ["anchor", "anchor-2", "anchor-3"]
    assert job.config.test_environment.resolved == {"anchor", "anchor-1", "anchor-2", "anchor-3"}
    account = job._trial_queue._pool._idle[0]
    assert account.scenario == ScenarioConfig(name="anchor-2", path=Path("scenarios/anchor-2"))
    assert account.account_mapping == {"PRIMARY": "account-of-anchor-2"}
    assert account.exports["PRIMARY"]["from"] == "account-of-anchor-2"


@pytest.mark.parametrize(
    ("pool", "regions", "match"),
    [
        (["anchor-9"], None, "not in the dataset"),
        (["anchor", "anchor-1"], None, "read-only trials"),
        (["anchor-1", "anchor-2"], {"anchor-2": ["eu-west-1"]}, "not interchangeable"),
    ],
)
def test_an_unusable_pool_is_refused_before_any_trial(
    monkeypatch: pytest.MonkeyPatch, pool: list[str], regions, match: str
) -> None:
    job = _pool_job(monkeypatch, regions=regions)
    with pytest.raises(ScenarioReferenceError, match=match):
        asyncio.run(job._install_account_pool(pool))
