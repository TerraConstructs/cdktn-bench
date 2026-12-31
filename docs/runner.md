# cdktn-bench runner — reference

Long-form material that would otherwise sit in a file header under
`cdktn_bench/`. Each section is referenced from the file it describes.

## Package layout

`cdktn_bench` extends `aws_bench` with one capability upstream refuses:
multi-step trials. `aws_bench/task/aws_trial.py`'s `AwsBenchTrial.create`
raises *"multi-step AWS tasks are not yet supported (per-step pre/post-invoke
credentialing is undefined)"*. Everything else — credential staging,
placeholder substitution, scenario admission gating, account reset, CLI flag
parsing, export collection, contamination checks — is inherited by import,
never vendored or copied.

- `cdktn_bench.trial` — `CdktnMultiStepTrial` (Harbor's `MultiStepTrial`
  workload plus aws-bench's AWS lifecycle, composed by MRO), the
  `TransientResetRetryMixin` both concrete trials carry, and `CdktnTrial`, the
  factory that dispatches on `task.has_steps`.
- `cdktn_bench.aws_transient` — the TRANSIENT/RESOLVED classification and the
  reset backoff bounds.
- `cdktn_bench.queue` — `CdktnTrialQueue`, `AwsBenchTrialQueue` with the trial
  factory re-pointed at `CdktnTrial`.
- `cdktn_bench.job` — `CdktnBenchJob`, `AwsBenchJob` with the queue re-pointed
  at `CdktnTrialQueue`.
- `cdktn_bench.cli` — the `cdktn-bench` console script: aws-bench's own Typer
  commands, wired to `CdktnBenchJob`.
- `cdktn_bench.scheduling` — opt-in: resets off the container slot, and an
  account pool (see "Scheduling" below).
- `cdktn_bench.fastscan_patch` — drops one closed service's lister from the
  pinned aws-bench's fast-scan (see "Fast-scan patch" below).

Design record: `docs/design/multistep-trial-investigation.md` (the composition
seam) and `DECISIONS.md` Amendment 26.

## CLI seam

`cdktn-bench` is a superset of `aws-bench`, not a multi-step-only side door: a
stepless task runs the identical single-step path (`CdktnSingleStepTrial`,
which is `AwsBenchSingleStepTrial` plus the reset retry below and nothing
else), a `[[steps]]` task runs `CdktnMultiStepTrial`. Gates and equipping therefore
have exactly one command to reason about. `aws-bench` stays installed,
importable, and unchanged; `scripts/run-bench.sh` execs `cdktn-bench`
(DECISIONS.md Amendment 27 §7).

`aws_bench.cli.jobs.start` is ~500 lines of flag declarations, config-file
loading, dataset resolution, preflight, ledger wiring, verification and result
printing. `cdktn_bench.cli` registers *the same function object* on its own
Typer app, so flag parity is total by construction rather than by maintenance.

`start` resolves its job class from the module global `AwsBenchJob` in
`aws_bench.cli.jobs`, and neither aws-bench nor Harbor offers an injection
point. `install_job_class` rebinds that one name before the app is built;
Python resolves module globals at call time, so the rebind takes effect for
every later `start`. That is a monkeypatch, so it is kept guarded (it refuses
to run if the symbol is missing or is not the class expected — an upstream
rename fails loudly at import instead of silently running single-step-only
jobs), idempotent, process-local (importing `aws_bench.cli.main` never imports
`cdktn_bench`, so the `aws-bench` console script is untouched), and tested by
`cdktn_bench/tests/test_cli_wiring.py`.

Nothing in this package may modify `aws_bench` or `harbor` source. This rebind
and the fast-scan patch below are the deliberate in-process exceptions, both
installed at import of `cdktn_bench.cli`.

## Fast-scan patch

AWS Migration Hub Refactor Spaces closed to new customers on 2025-11-07, and
`ListEnvironments` now answers `403 ForbiddenException` on every account that was
never onboarded. The pinned aws-bench records that as a failed lister for
`AWS::RefactorSpaces::Environment`; its environment verification tolerates a
failed type only when the error matches `_REGION_UNAVAILABLE_SIGNALS`
(`resource_management/verify/manager.py`), which `ForbiddenException` does not,
so verification fails closed with `EnvironmentVerifyError` (`cli/jobs.py`). No
account can create the resource, so skipping the type cannot hide an orphan.

`cdktn_bench.fastscan_patch.install` patches two module globals of the pinned
package, in-process, when `cdktn_bench.cli` is imported:

- `lister_registry.DISABLED_LISTERS` gains `("migration-hub-refactor-spaces",
  "list_environments")`, so the host scan never calls the API.
- `FastScanManager.project` drops that lister's raw key before projecting. The
  default scan backend runs in a management-account Lambda zipped from the
  installed package, which still calls the lister; both backends project on the
  host through this one method, so the result never carries the failure.

It covers every `cdktn-bench` command, `env setup`/`env cleanup` included. The
upstream `aws-bench` console script stays unpatched. `install` refuses to run
when either global no longer has the shape it patches, and
`cdktn_bench/tests/test_fastscan_patch.py` fails when the pinned package's lister
row, disabled-set lookup, raw key or projection path changes. Remove the module
once the pin includes an upstream fix that skips the type or tolerates the 403.

## AWS-managed filter patch

`env cleanup` reports every resource absent from an account's pre-setup baseline
as an orphan, and on any orphan it fails, keeps the baselines and keeps the
account's contamination flag, so `env setup` and every trial on that shard are
refused. The pinned aws-bench drops AWS-owned defaults through
`comparators.AWS_MANAGED_FILTERS` first, but that registry has no rule for
defaults AWS started creating in every account after the baselines were
captured:

| Scan type | AWS-owned identifier | Rule |
| --- | --- | --- |
| `AWS::gamelift::*` | hosting locations (`us-east-1`, `us-east-1-atl-2`) | Region or Local Zone name; a customer location must start `custom-` |
| `AWS::ElastiCache::User` | `default`, `default.iam-user` | `default` or `default.*` |
| `AWS::ElastiCache::UserGroup` | `default.iam-user-group` | `default.*` |
| `AWS::SSM::PatchBaseline` | AWS-provided baselines | ARN owned by the AWS baseline account for us-east-1 |
| `AWS::SecurityHub::Standard` | published standards | ARN with an empty account |
| `AWS::SSO::Instance` | the organization's IAM Identity Center instance | ARN listed in `CDKTN_BENCH_ORG_IDENTITY_CENTER_INSTANCES` |

The Identity Center rule is the one not owned by AWS: an organization instance
belongs to the management account, is listed in every member account and can be
deleted from none, and its ARN has no account in it. The operator names it in
the variable (comma-separated ARNs, read from `sso-admin list-instances` in the
management account); unset, every instance counts as new, so an account-level
instance created in a shard still surfaces. A reset must never be the fix for
it. Re-capturing the baselines with `env setup` makes the rule unnecessary.

The GameLift lister carries no CloudFormation type, so its locations land in
the service's synthetic bucket, which upstream's `AWS::GameLift::Location` rule
never sees. Each identifier was read live in a shard that never ran a scenario
touching the service, so AWS created it.

`cdktn_bench.aws_managed_patch.install` adds one predicate per type to that
registry, in-process, at import of `cdktn_bench.cli`, keeping any upstream
predicate for the same type. `cdktn_bench/tests/test_aws_managed_patch.py` holds
the registry shape and shows a customer-created identifier of each type still
surfaces. Remove a rule once the pin filters that identifier itself.

## Trial composition (MRO)

Rather than build a multi-step engine (Harbor ships one at
`harbor/trial/multi_step.py`) or vendor aws-bench's ~450 lines of STS /
credential-file / account-reset code, the two are composed by multiple
inheritance:

    class CdktnMultiStepTrial(
        TransientResetRetryMixin, MultiStepTrial, AwsBenchSingleStepTrial
    )

C3 linearises that to:

    CdktnMultiStepTrial -> TransientResetRetryMixin -> MultiStepTrial
                        -> AwsBenchSingleStepTrial -> SingleStepTrial
                        -> Trial -> ABC -> object

which resolves each method to the class that should own it. The table is
asserted by `cdktn_bench/tests/test_trial_mro.py`, not merely documented here:

| Method | Resolves to |
| --- | --- |
| `_run` / `_run_step*` | `MultiStepTrial` — the multi-step workload |
| `run` | `AwsBenchSingleStepTrial` — log context plus post-trial scenario reset |
| `_prepare` | `AwsBenchSingleStepTrial` — contamination check, placeholder seed, task-level pre-invoke; runs **once**, before all steps |
| `_run_agent_phase` | `AwsBenchSingleStepTrial` — placeholder substitution plus staged agent creds, **per step** |
| `_run_shared_verifier` | `AwsBenchSingleStepTrial` — staged verifier creds, per step |
| `_stop_agent_environment` | `AwsBenchSingleStepTrial` — post-invoke teardown, once |
| `_init_logger` / `_setup_agent_environment` | `AwsBenchSingleStepTrial` |
| `_reset_scenario_account` | `TransientResetRetryMixin` — the reset retry below |

Zero-argument `super()` inside the inherited aws-bench methods still resolves
correctly, because it walks the *instance's* MRO, not the defining class's
bases.

Three deliberate overrides beyond the MRO:

1. `__init__` — both `SingleStepTrial.__init__` and `MultiStepTrial`'s parent
   chain would run guards that contradict each other for a steps task
   (`SingleStepTrial` raises on `has_steps`). The override sets the pre-`super()`
   state both classes establish and then calls `Trial.__init__` directly.
2. `_recover_outputs` — the MRO would give `MultiStepTrial`'s, which stops the
   environment inside the *cancel* path (a multi-minute post-invoke reset that
   strands Ctrl-C). aws-bench defers that to `_finalize`; the override
   re-asserts those semantics.
3. `_prepare_step` — the credentialed per-step harness hook
   (`_run_step_pre_invoke`), which is the concrete answer to the "per-step
   pre/post-invoke credentialing is undefined" objection upstream raises when
   it refuses multi-step AWS tasks.

Plus one scoring override: `_select_multi_step_reward` defaults to `final`
rather than Harbor's `mean` (DECISIONS.md Amendment 26).

## Post-trial reset retry

`TransientResetRetryMixin` is mixed in ahead of `AwsBenchSingleStepTrial` on
both concrete trials — `CdktnSingleStepTrial` (a stepless task) and
`CdktnMultiStepTrial` — so a stepless task now runs upstream's single-step
path plus this one override and nothing else.

The rule: **a reset that AWS never answered is re-run; a reset AWS refused is
not.** The failure text is classified by `cdktn_bench/aws_transient.py` —
TRANSIENT (read/connect timeout, connection reset, throttling, 5xx) or RESOLVED
(`AccessDenied`, a stack that cannot be deleted, anything the service actually
answered). A timeout the HARNESS imposed — `PhaseTimeoutError` for a reset
phase, a stack-deletion deadline — is RESOLVED, matched on the exception type:
it is a deterministic verdict, and re-running it spends another 7-13 minute
reset pass to earn the identical answer.

Only TRANSIENT is retried, at most `MAX_RESET_ATTEMPTS` times and only while
`MAX_RESET_RETRY_WALL_S` of budget is left — a clock that starts before attempt
1 and counts each attempt's own duration, because a reset pass is minutes long
and counting only the sleeps between attempts would bound nothing an operator
waits on. The honest bound on added delay is therefore one budget plus the pass
already running when it runs out.

Every attempt logs its classification: INFO while retrying, ERROR for the last
one, so an operator at the default level still learns why the reset was given
up on. A pass that RAISED ends at upstream's `Post-trial reset raised` error,
not at the contamination message — tags are applied inside a pass, so a pass
that raised before that point left the account unflagged and claiming otherwise
would be false.

Contamination is upstream's and is not re-implemented: aws-bench flags the
account inside each reset pass (`ScenarioTrial._apply_contamination_tags` marks
on failure, clears on success), so a retry that succeeds clears the flag its
predecessor set, and a reset that reports failure ends at the same
operator-facing error as before. A failed `reset.sh` counts as a failed reset
and flags every account of the trial. Each attempt builds upstream's reset
config: the name `scenario-reset-<trial name>`, which the scenario container's
Docker name derives from, so concurrent resets on one daemon never remove each
other's container; the `awsbench.role=scenario-reset` label; and the
`skip_framework_reset` gate (the task's `[concurrency]` flag and a post_invoke
that exited 0). A retry appends `-retry-<n>` rather than overwriting the
evidence. Every name starts with `RESET_TRIAL_NAME_PREFIX`, which is what
`metrics/extract_signals.py` matches to keep reset artifacts out of the
per-trial rows; `test_reset_config_matches_upstreams_own` holds the config to
upstream's.

Asserted by `cdktn_bench/tests/test_reset_retry.py`; the classifier is held
identical to the container-side `tests/_live_lib.py` table by
`cdktn_bench/tests/test_transient_classifier.py`.

## Queue override

`AwsBenchTrialQueue` owns two things: the per-scenario readers-writer admission
gate (`_run_trial`) and the retry loop (`_execute_trial_with_retries`). The
gate is kept verbatim by inheritance — it is what guarantees one mutating trial
per AWS account at a time, and multi-step changes nothing about it. Only the
retry loop is overridden, and its single cdktn-relevant line is which factory
builds the trial:

    upstream:  trial = await AwsBenchTrial.create(trial_config)   # refuses [[steps]]
    here:      trial = await CdktnTrial.create(trial_config)      # dispatches on has_steps

Upstream reads `AwsBenchTrial` as a module global inside its own loop body
(`aws_bench/task/queue.py`), and neither Harbor's `TrialQueue` nor
`AwsBenchTrialQueue` exposes a factory hook. The alternatives were rebinding
`aws_bench.task.queue.AwsBenchTrial` (a process-global mutation of upstream,
invisible at the call site) or copying the whole queue. The override is the
smallest honest seam. Because a hand-mirrored copy that nothing compares
against would silently keep running the previous release's retry semantics
after an aws-bench bump, `cdktn_bench/tests/test_queue_drift.py` diffs it
against upstream's own normalized source, and
`cdktn_bench/tests/test_dispatch.py` exercises the dispatch.

## Scheduling

Upstream runs a trial as one unit: the scenario's gate, then one `-n` slot, then
container, then account reset, and both are released when the reset ends. A reset
runs no container (the redeploy case below aside) and spends almost all of its
seven minutes waiting for two account scans, so on more accounts than `-n` it
keeps a container from starting. A task also runs only on the account its
`scenario_id` names, so the wall time of a battery is that of its busiest account.

Two environment variables change this. With both unset or empty, `CdktnBenchJob`
installs `CdktnTrialQueue` and `cdktn_bench/scheduling.py` does nothing.

| Variable | Effect |
| --- | --- |
| `CDKTN_BENCH_RESET_SLOTS=<n>` | A trial gives its `-n` slot back once its container is gone; its reset takes one of `n` reset slots. The account stays held until the reset ends. |
| `CDKTN_BENCH_ACCOUNT_POOL=<scenario>,...` | A mutating trial runs on any idle account of the list instead of its task's own. Read-only trials keep their own account. |

Set `n` to the number of mutating accounts. `-n` then means containers, and is
bounded by host memory. The exception is a reset that deleted a baseline stack: it
redeploys from a scenario container, which counts against `n` and not `-n`.

**What the pool moves.** `scheduling.rebind` replaces the five fields of
`AwsBenchTrialConfig` that name an account (`scenario`, `scenario_id`,
`account_mapping`, `regions`, `exports`) on a copy of the trial's config, before
the trial is built. Credentials, contamination check, reset, baseline key and
scenario hash are all read from those fields, so upstream code needs no change.
The values come from upstream's own `_build_trial_config`. A trial's `config.json`
therefore names the account it ran on, and `metrics/emit_job_rows.py` takes the
row's `scenario` from it; `result.json`'s task path still names the home shard.

**What is refused at job start.** A pool naming a scenario outside the dataset,
one a read-only trial of the job runs on, or one whose `account_tags` or `regions`
differ from the selected tasks'. The pre-run verification covers every pool
account. `make shards` is what keeps the shards otherwise identical.

**Failed resets.** An account counts as usable only after a reset pass succeeded
in this process. Without a pool, the next trial on it is refused with
`AccountContaminatedError` and its own reset is the next attempt, as today; the
queue refuses even when the reset raised before upstream could set its flag. With
a pool, the account is set aside and other accounts take the trials. When no
account can come back clean, set-aside ones are lent again, so the remaining
trials void instead of waiting.

**Limits.** A pooled job cannot be resumed: its trial configs name accounts the
planned ones do not, and upstream refuses the mismatch. Run the missing tasks as
a new job. Two jobs must not share a pool account; nothing locks across processes.

Asserted by `cdktn_bench/tests/test_scheduling.py`, on a virtual clock.

## Model endpoint

`scripts/run-bench.sh --model-endpoint URL` runs the same pinned Claude Code CLI
against an Anthropic-compatible endpoint that serves another model (DECISIONS.md
Amendment 74, the local-model comparison). It is off by default, and without it
the runner's argv is unchanged.

| Flag | Environment | Meaning |
| --- | --- | --- |
| `--model-endpoint URL` | `CDKTN_MODEL_ENDPOINT` | The endpoint's `https://` base URL. |
| none | `CDKTN_MODEL_ENDPOINT_TOKEN` | Its bearer token. Environment only. |
| `-m ID` | `MODEL` | The id the endpoint serves the model under, passed through unchanged. Required: the default is a Claude model id. |
| `--context-limit N` | `CDKTN_MODEL_CONTEXT_LIMIT` | Tokens of context the endpoint serves per request. Required, no default. |
| `--endpoint-label LABEL` | `CDKTN_MODEL_ENDPOINT_LABEL` | Name of the served configuration, written to every row. Required; never a hostname. |

**What the trial receives.** `ANTHROPIC_BASE_URL`; the token as
`ANTHROPIC_AUTH_TOKEN` (and, by Harbor, as `ANTHROPIC_API_KEY`);
`ANTHROPIC_MODEL`, the sonnet, opus and haiku aliases, the subagent model and
`ANTHROPIC_SMALL_FAST_MODEL` all set to `-m`; `CLAUDE_CODE_MAX_CONTEXT_TOKENS`
from `--context-limit`; and `CLAUDE_CODE_ATTRIBUTION_HEADER=0`.

**Why the URL is exported, not passed with `--ae`.** Harbor's Claude Code agent
keeps the model id whole and sets the aliases only when `ANTHROPIC_BASE_URL` is in
the runner's own environment. A literal `--ae` would also be written into every
`config.json`. The token goes as the `--ae` template
`ANTHROPIC_AUTH_TOKEN=${ANTHROPIC_AUTH_TOKEN}`, which Harbor resolves from the
runner's environment and stores unresolved. `--dry-run` prints `<redacted>` for
both.

**No Claude credential travels.** Harbor forwards `CLAUDE_CODE_OAUTH_TOKEN` and
`ANTHROPIC_API_KEY` wherever the base URL points, so in this mode the wrapper
unsets both and skips the token file.

**Refused.** A missing model id, token, limit or label; a URL that is not
`https://` or that carries credentials (`user:pass@host`); a label containing the
endpoint's host, compared without case; another agent than `claude-code`; Bedrock
variables in the shell; a pass-through `--ae` of any `ANTHROPIC_*` variable,
`CLAUDE_CODE_OAUTH_TOKEN`, `CLAUDE_CODE_USE_*`, `CLAUDE_CODE_SUBAGENT_MODEL` or
`CLAUDE_CODE_ATTRIBUTION_HEADER`, which Harbor would apply over the wrapper's own
and so send a Claude credential to the endpoint or run another model than the row
names; and, in every mode, a pass-through `--ae` of
`ANTHROPIC_BASE_URL`, `ANTHROPIC_AUTH_TOKEN`, `CLAUDE_CODE_MAX_CONTEXT_TOKENS`,
`CDKTN_BENCH_ENDPOINT_LABEL` or `CDKTN_BENCH_CONTEXT_LIMIT`. Without the flag, an
`ANTHROPIC_BASE_URL` left in the shell is refused too, because Harbor would use it
and the rows would not say so.

**What is recorded.** `CDKTN_BENCH_ENDPOINT_LABEL` and
`CDKTN_BENCH_CONTEXT_LIMIT` in `config.json` `agent.env`, from which
`gates/emit_result.py::read_model_endpoint` fills the row's `custom_endpoint`,
`endpoint_label` and `context_limit_tokens`. The limit has its own variable
because Harbor redacts any variable whose name contains `TOKEN`. The agent can
read its own environment, so the URL and token may appear in a transcript under
`jobs/`, which is git-ignored; do not publish transcripts of such a run unread.

**Shell tracing.** Under `bash -x` the wrapper suspends the trace while it reads
its arguments and leaves it off for an endpoint run, since a trace prints the URL
and token wherever they are read.

**Jobs dir.** The default replaces `/` and `:` in the model id with `-`, since a
colon in the path would be read as a separator in the trial's bind mounts.

**Operator checks the transcript cannot make.** On a server whose stream reports an
estimated prompt size (Ollama does), `max_prompt_tokens` and the truncation void are approximate;
the server's per-request truncation count and largest real context are the evidence (DECISIONS.md
Amendment 77). Send a warm-up prompt before a run, and compare arms on total input, output and
calls, since a prompt cache shared across trials makes uncached input depend on trial order. A server that truncates a long
prompt and reports the shortened size is invisible to the truncation void
(`docs/gates.md`, "Validity classes"). Count the server's truncation log lines
for the run; the smoke protocol in Amendment 74 requires none. A session that
ended on any status before one call was answered is void. After an answered call, one that
ended on HTTP 500 is scored, because a server answers 500 for a tool call it
cannot parse; a server crash answers 500 as well, so also check the server's log
for a crash or restart during the run.

Asserted by `test/test_run_bench_wrapper.py` (`TestModelEndpoint`,
`TestWithoutModelEndpoint`) and `gates/tests/test_emit_result_endpoint.py`.
