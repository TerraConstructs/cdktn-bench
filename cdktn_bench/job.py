"""CdktnBenchJob — AwsBenchJob with the cdktn trial queue installed.

``AwsBenchJob`` resolves tasks, scenarios, accounts and CloudFormation exports
in ``create``, then swaps Harbor's queue for its own in ``__init__``. All of
that is inherited untouched; the single override re-swaps the queue for
``CdktnTrialQueue`` so ``[[steps]]`` tasks reach ``CdktnMultiStepTrial``.

``AwsBenchJob.create`` is a ``classmethod`` that ends in ``cls(...)``, so it
already returns a ``CdktnBenchJob``. The override here only adds the opt-in
account pool of ``cdktn_bench.scheduling``.
"""

from __future__ import annotations

from types import SimpleNamespace

from aws_bench.account_management.manager import AccountManager
from aws_bench.cli.job_config import AwsBenchJobConfig
from aws_bench.dataset.exceptions import ScenarioReferenceError
from aws_bench.dataset.task_config import ConcurrencyMode
from aws_bench.logging.logger import get_logger
from aws_bench.resource_management.export_collector import collect_account_exports
from aws_bench.task.job import AwsBenchJob

from cdktn_bench.queue import CdktnTrialQueue
from cdktn_bench.scheduling import (
    ACCOUNT_POOL_ENV,
    RESET_SLOTS_ENV,
    ScheduledTrialQueue,
    account_pool_from_env,
    reset_slots_from_env,
)

__all__ = ["CdktnBenchJob"]

logger = get_logger(__name__)


class CdktnBenchJob(AwsBenchJob):
    """aws-bench's run-side Job, building cdktn trials."""

    def __init__(self, config: AwsBenchJobConfig, **kwargs) -> None:
        """Install ``CdktnTrialQueue``, preserving the hooks the base wired.

        ``super().__init__`` runs Harbor's ``Job.__init__`` (which builds the
        base queue and registers the progress hooks) and then aws-bench's own
        swap to ``AwsBenchTrialQueue``. We replace that queue in turn, carrying
        its ``_hooks`` across exactly as aws-bench carries Harbor's — so the
        progress UI, ledger, and result plumbing stay wired.
        """
        super().__init__(config, **kwargs)
        queue_kwargs = {
            "n_concurrent": self.config.n_concurrent_trials,
            "retry_config": self.config.retry,
            "hooks": self._trial_queue._hooks,
        }
        reset_slots = reset_slots_from_env()
        pool = account_pool_from_env()
        if reset_slots is None and not pool:
            self._trial_queue = CdktnTrialQueue(**queue_kwargs)
            return
        logger.info(
            "Trial scheduling: %s=%s %s=%s",
            RESET_SLOTS_ENV, reset_slots, ACCOUNT_POOL_ENV, ",".join(pool) or None,
        )
        self._trial_queue = ScheduledTrialQueue(**queue_kwargs, reset_slots=reset_slots)

    @classmethod
    async def create(cls, config: AwsBenchJobConfig) -> CdktnBenchJob:  # type: ignore[override]
        job = await super().create(config)
        if pool := account_pool_from_env():
            await job._install_account_pool(pool)
        return job

    async def _install_account_pool(self, names: list[str]) -> None:
        """Let this job's mutating trials run on any scenario account in ``names``.

        Upstream resolves only the scenarios the selected tasks reference, so the
        pool's other accounts are resolved here, and ``run_scenarios`` is widened
        so the pre-run verification covers every account a trial can reach.
        """
        by_name = {
            scenario.name: (descriptor, scenario)
            for descriptor, scenario in (await self.config.dataset.get_scenarios()).items()
        }
        if unknown := sorted(set(names) - set(by_name)):
            raise ScenarioReferenceError(
                f"{ACCOUNT_POOL_ENV} names scenarios not in the dataset: {unknown}. "
                f"Available: {sorted(by_name)}."
            )
        read_only = {
            c.scenario_id
            for c in self._trial_configs
            if c.concurrency_mode is ConcurrencyMode.READ_ONLY
        }
        if shared := sorted(read_only & set(names)):
            raise ScenarioReferenceError(
                f"{ACCOUNT_POOL_ENV} includes {shared}, which this job's read-only trials "
                "run on; a mutating trial there would change the account under them."
            )

        def shape(name: str) -> tuple:
            info = by_name[name][1].manifest.scenario
            return tuple(info.account_tags), tuple(info.regions)

        homes = {c.scenario_id for c in self._trial_configs} - read_only
        if len({shape(name) for name in homes | set(names)}) > 1:
            raise ScenarioReferenceError(
                f"{ACCOUNT_POOL_ENV} mixes scenarios whose account_tags or regions differ "
                "from the selected mutating tasks'; their accounts are not interchangeable."
            )

        used = sorted(read_only | set(names))
        self._run_pairs = {name: by_name[name] for name in sorted(homes | set(used))}
        self.run_scenarios = [by_name[name][1] for name in used]
        self.config.test_environment = AccountManager().resolve_test_environment(
            self.config.env_name,
            {n: set(s.manifest.scenario.account_tags) for n, (_, s) in self._run_pairs.items()},
        )
        self._account_exports = collect_account_exports(
            targets={
                account_id: set(by_name[name][1].manifest.scenario.regions)
                for name in names
                for account_id in self.config.test_environment.mapping_for(name).values()
            }
        )
        # Upstream's own builder binds a config to an account; only the binding
        # fields of these are ever read (scheduling.rebind).
        task_config, _ = self._task_pairs[0]
        self._trial_queue.use_pool(
            self._build_trial_config(
                task_config=task_config,
                task=SimpleNamespace(
                    config=SimpleNamespace(
                        scenario=SimpleNamespace(scenario_id=name),
                        concurrency=SimpleNamespace(mode=ConcurrencyMode.MUTATING),
                    )
                ),
                agent_config=self.config.agents[0],
            )
            for name in names
        )
