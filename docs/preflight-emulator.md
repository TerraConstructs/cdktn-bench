# Emulator pre-flight

`gates/preflight_emulator.py` runs a task's seed, its reference solution and
its broken fixtures against a local AWS emulator and checks that the task's
real `tests/test.sh` grades them the way the offline falsifiability gate
expects: every non-broken solution 1.0, every `solution/broken/*` 0.0.

## What it is for

Catching seed and oracle defects before live batteries are spent. Plan-only
gates never deploy, so a seed that fails at apply time, or a live check that
reads the wrong attribute, survives them. Example: a seed that failed live with
`NoSuchKey` because `aws_s3_object.id` is `bucket/key` on aws provider 6. Here
the seed really deploys, the arm's own deploy command really runs, and the live
tiers (live check, idempotence, teardown) really execute.

## What it is not

- **Not a trial mode and not a source of rows.** Live AWS is the only trial
  mode and the only source of result rows (DECISIONS.md Amendment 32; this
  tier's status is Amendment 53, DRAFT). The gate writes no `*.row.json` and
  exits 3 if one appears under its output directory.
- **Not evidence that a task is correct on AWS.** An emulator once produced
  false greens on this corpus (`docs/design/floci-fidelity-spike.md`). A green
  pre-flight says the seed and oracle are not obviously broken; only a live run
  says more.

## How to run

```sh
make build-arms                      # the arm images stand in for task images
make preflight-emu TASK=tasks/anchor-4/lambda-alias-tracks-unpublished-latest-awscdk
make preflight-emu-all               # every task the allowlist opts in
make preflight-emu TASK=... PREFLIGHT_EMU_FLAGS=--ignore-allowlist   # gather evidence
```

Output: `.preflight-emu/<run>/` (gitignored) holds `summary.json` (emulator
image and digest, arm image ids, every verdict) and per fixture the
`layout/bootstrap/seed/solve/deploy/verifier` logs plus the copied
`/logs/verifier`. Exit 0 only when every fixture matched.

Per fixture, from scratch: a network, an emulator, the arm container
(`cdktn-bench/<arm>:dev` with the task's workspace copied over it; refused if
the task's `environment/` differs from the arm's beyond the workspace sources),
the module registry sidecar on `hcl_modules`, then `cdk bootstrap` (awscdk) →
`pre_invoke/pre_invoke.sh` → the fixture's `solve.sh` with `LIVE=1` (its
author's live rollout, where it has one) → the spec's
`output_contract.deploy_command` (only on a task with a live tier, below) →
`tests/test.sh` with `[verifier].env`.

**The pre-flight does to the account what the live trial does.** A spec with
no live tier (`verifier.live_check`, `idempotence`, `teardown` and
`neighbours` all disabled; idempotence and teardown require the live check) is
graded live by planning from empty state: nobody deploys. So the pre-flight
skips the deploy and the table's deploy column says `not run`; expectations
stay 1.0 for the reference and alternatives, 0.0 for broken fixtures.
Deploying first would put the plan on deployed state, where module-body `data`
sources move from `planned_values` to `prior_state` and attachment ARNs become
known, and tier-1 Rego written against the plan-time shape wrongly fails
correct solutions. The decision reads the spec model, never the task's files.
The multi-step path always deploys, as its agent phase does live.

**What a static-only task gains here.** Only the arm image: its static tiers
(plan or synth, then the Rego) run inside `cdktn-bench/<arm>:dev`, with that
image's toolchain, provider mirror and module registry, under an assumed-role
session from the emulator instead of the host gates' stub. Nothing reaches the
emulator's resources, so it says nothing about AWS that the offline
falsifiability gate does not; it catches fixtures that only work with host
tools or host-side state.

**Seeded files.** A spec with `seeded_files` gets a generator-appended block
at the end of its task Dockerfile (a comment header, `WORKDIR`, one `COPY
<workspace>/<rel> ./<rel>` per seeded file). The check accepts the task
Dockerfile only when it equals what the generator emits for that spec on the
arm's Dockerfile (`expected_task_dockerfile`, which reruns the generator's own
`write_environment` and `patch_dockerfile_workspace_copies`). Those files are
workspace sources, copied in per fixture with the rest, so the arm image still
stands in. Any other difference is refused.
On a task with the neighbours tier (`docs/out-of-band-neighbours.md`) the seed
step must leave `/logs/neighbours-record.json` saying `neighbours_recorded`
(or, with a §2.7.1 seed deploy, the seed receipt saying `seed_deployed`). A
broken fixture named for a catch must leave `neighbours-result.json` saying
that catch's `neighbours_outcome` on this arm (`specs/SCHEMA.md` §3; `any`
accepts every outcome); every other fixture must leave it saying `pass`.
`broken/neighbour-destroyed` must leave it saying `fail`, with reward 0.0 when
the tier gates or `verifier.neighbours.live_check_depends` says the live check
reads the neighbours, and 1.0 otherwise.
Toolchain scratch dirs are tmpfs, so a fixture leaves nothing on the Docker
disk. Containers and networks are `preflight-emu-*` and removed afterwards.

## Multi-step tasks

A task whose `task.toml` declares `[[steps]]` runs each fixture as the step
sequence `cdktn_bench/trial.py::CdktnMultiStepTrial` runs, in one emulator and
one arm container for all its steps, so the workspace, the Terraform/CDK state
and the deployed resources carry from one step to the next exactly as in the
one live container. Still fresh per fixture.

Once, before step 1: the layout, `cdk bootstrap` on awscdk, and the task-level
`pre_invoke/pre_invoke.sh` if the task has one (aws-bench runs that at agent
environment setup, before any step). Then per step `<name>`:

1. `steps/<name>/pre_invoke/pre_invoke.sh`, if present: uploaded to
   `/pre_invoke`, run there under the pre-invoke role, required to exit 0 and
   leave `/logs/pre_invoke/placeholder.json` (aws-bench's `ScriptRunner`),
   then both removed. A failure ends the sequence unscored, as the live step
   aborts.
2. The agent phase: `/logs/agent` emptied, then the step's `solve.sh` under
   the agent role with `./tests` staged as the falsifiability gate stages it
   (root `tests/` then `steps/<name>/tests/`), then the arm's
   `output_contract.deploy_command`.
3. The verifier: `/tests` and `/logs/verifier` emptied, root `tests/` and then
   `steps/<name>/tests/` copied in (Harbor's `_resolve_tests`), and
   `/tests/test.sh` run under the verifier role with the task-level
   `[verifier].env` overlaid by the step's `[steps.verifier].env`.
4. The `min_reward` gate: a step below its `min_reward` ends the sequence.

The last step run is the one scored (`multi_step_reward_strategy = "final"`,
cdktn's default; any other strategy is refused). Per step, logs land in
`<fixture>/<step>/` with that step's `/logs/verifier` copy.

**Which `solve.sh` runs at which step.** Each step but the last runs its own
reference, `steps/<name>/solution/solve.sh`. The last step runs the fixture:
the task-root `solution/solve.sh`, an alternative beside it, or a
`solution/broken/<catch>/solve.sh`. That is where the layout declares a
fixture's step: the task-root `solution/` tree is the final step's
(`specs/SCHEMA.md` multi-step layout), so a root broken fixture is broken at
the final step, reached through green earlier steps. A fixture at
`steps/<name>/solution/broken/<catch>/solve.sh` (a legal hand-authored path;
no task has one yet) is broken at that step: earlier steps run their
references and the sequence ends there, which the live trial does only when
that step's `min_reward` gates, so an ungated one is refused.

**A fixture's own form of an earlier step.** An alt or broken fixture whose
mistake spans steps ships `<fixture dir>/steps/<earlier step>/solve.sh`, and
that runs in place of the step reference, still expected to score 1.0
(`specs/SCHEMA.md` multi-step layout; `gen.fixture_step_solves`). The case
that needs it: apigw-redeploy's `stale-deployment-no-triggers`. A trial that
omits `triggers` omits it at step 1 too. Replayed after the step reference,
which has `triggers`, the fixture's step-2 removal of the block is itself a
forced replacement, so the stage gets a fresh deployment, `/status` is served
and the catch never fires. A form naming no earlier step, or a form directory
without its `solve.sh`, is refused.

**Expectations.** The reference and alternatives must score 1.0 at every
step, not only the last. A broken fixture must score 1.0 at every step before
its own (otherwise the live trial would stop early and score the wrong step)
and 0.0 at its own.

**Neighbours, mutations and receipts.** With the neighbours tier on a
multi-step task (non-gating there, `specs/SCHEMA.md` §5.3), every step before
the scored one must leave `neighbours-result.json` saying `pass`, and the
scored step what the single-step rule above expects. `broken/neighbour-destroyed`
deletes its neighbour after the final step's `solve.sh`, by running
`tests/neighbours.py destroy-one` directly, since its own `LIVE=1` branch would
also select the reference's live rollout. A step declaring out-of-band
mutations runs them in its `pre_invoke.sh`, item 1 above, against the
emulator's S3 and SQS; a step's cross-step receipts live in `/logs`, which the
one container keeps across steps, as live.

**Deviations from the live trial.**

- **No `LIVE=1` on multi-step fixtures.** Their `LIVE` branches are manual
  proofs that deploy every revision themselves and tear the stack down in an
  `EXIT` trap, which would erase the state the next step must start from. The
  fixture runs its offline branch (writes the step's files and runs that
  step's static tiers), and the harness then runs the arm's deploy command, as
  the agent does in the live trial.
- **No agent, so no `{{placeholder}}` substitution** into step instructions and
  no `/logs/agent/agent-output.json`; a live check that reads it falls back to
  its own discovery (apigw-redeploy's finds the API by name).
- **`steps/<name>/workdir/` and per-step `setup.sh`/healthchecks are not run.**
  The generator emits none.
- **The task-level `[pre_invoke].env` is not passed** to either pre_invoke, as
  for the single-step seed.

**Reaching a REST API stage.** A live check that builds
`https://<id>.execute-api.us-east-1.amazonaws.com/<stage>/` itself (apigw-redeploy's)
must reach the emulator, not AWS. After every deploy, single- and multi-step
alike, the gate lists the emulator's REST APIs; once one exists it adds the
gate CA to the arm container's system trust store (urllib and curl do not read
`AWS_CA_BUNDLE`), starts a TCP forwarder on `127.0.0.1:443` to the emulator,
and maps each `<id>.execute-api.us-east-1.amazonaws.com` to `127.0.0.1` in
`/etc/hosts`. The emulator's certificate names `*.execute-api.us-east-1.amazonaws.com`.
With no REST API the step is a single list call. Measured on this image: the
emulator routes an invoke by that `Host` header, and serves a stage's
deployment snapshot, not the live resource tree: a route added after the
deployment answers `403 {"message":"Missing Authentication Token"}`, as AWS does,
until a new deployment is put on the stage.

**State is fresh per fixture, not per task.** Measured: a second hcl_raw
seed against an emulator still holding the first fails at once
(`EntityAlreadyExists` on the function's role), as an unreset live account
would. The emulator starts in about two seconds, so isolation is cheap.

**Credentials.** The emulator's per-run root keys are read from inside its
container and used only to create each role the task's phases assume
(`pre_invoke_role_name`, `agent_role_name`, `verifier_role_name`, else
`OrganizationAccountAccessRole`) and assume it. Each phase runs under its own
assumed-role session, the identity shape a live trial holds. Nothing is
written to a host file; no real credential is ever present.

**Endpoints, purely through environment** (no generated file changes):
`AWS_ENDPOINT_URL=https://<emulator IP>:9297` — an IP literal makes every SDK,
the Terraform provider included, address S3 path-style, which the provider has
no environment switch for; `AWS_ENDPOINT_URL_S3_CONTROL=https://emu.test:9297`
and `AWS_ENDPOINT_URL_SFN=https://sfn.emu.test:9297` for the SDKs that prepend
a host label (`000000000000.`, `sync-`), each prefixed name a network alias of
the emulator; `AWS_CA_BUNDLE` and `NODE_EXTRA_CA_CERTS` point at a CA made per
invocation and handed to every emulator through `EMULATOR_TLS_CA_CERT/KEY`.
`*.localhost` names do not work here: glibc in the arm images resolves them
to the arm container's own loopback.

## The allowlist rule

`gates/preflight_emulator_allowlist.toml` names `(spec, arm)` pairs, each with
the evidence. A pair is added only after a run in which the seed deployed,
every reference scored 1.0 and every broken fixture 0.0, and where the
emulator's behaviour on the services the oracle reads was checked against the
divergences below. A task where the emulator gives a false green or a false
red stays off, with its measured reason in the table below. Every entry is
re-proved when `EMULATOR_IMAGE` moves.

## Known emulator divergences that matter

- **IAM is partially enforced.** A missing permission that fails live can pass
  here; an oracle whose catch is an access-denied stays off the list.
- **Lambda runs in QuickJS / RustPython**, not the AWS runtimes. Handler
  behaviour that depends on Node/Python built-ins or the AWS SDK in the
  runtime can diverge.
- **Lambda accepts a nonexistent execution role**, so a role-wiring mistake
  that fails `CreateFunction` live deploys here.
- **S3 refuses notification entries with an empty `Id`.** Real S3 accepts a
  `PutBucketNotificationConfiguration` whose entries carry `Id: ""` or no `Id`
  and assigns each a generated id; it refuses only a non-empty id used twice
  (DECISIONS.md Amendment 64). The emulator refuses two empty ids as the same
  id, which is what aws-cdk-lib's notification handler writes back for foreign
  entries on update, so `s3-notification-on-unowned-bucket`'s awscdk step-02
  rows are red here and expected green live.
- **No propagation delay.** IAM, alias and DNS changes are visible at once; a
  live check that must poll through eventual consistency is not exercised.
- **Verifiers that hardcode `*.amazonaws.com` hosts** reach the emulator only
  for REST API stage invokes (above); any other hardcoded AWS host leaves
  the container for the internet and fails.

## Measured results

Image `1.0.1029.1@sha256:4e9bdc45…cce`. "live-only" counts broken fixtures
that pass the static tiers and are caught by a live tier on the emulator.
"neighbours" is the generator-owned `broken/neighbour-destroyed` fixture: on
these non-gating specs it must score 1.0 with the tier reading `fail`, while
every other fixture reads `pass`. It is not counted under "broken".

| task | arm | reference | broken | live-only | neighbours | task wall |
|---|---|---|---|---|---|---|
| lambda-alias-tracks-unpublished-latest | awscdk | 1.0 | 0.0 ×3 | 1 | fail as expected | 11.3 min |
| lambda-alias-tracks-unpublished-latest | hcl_raw | 1.0 | 0.0 ×3 | 0 | fail as expected | 10.3 min |
| lambda-alias-tracks-unpublished-latest | hcl_modules | 1.0 | 0.0 ×3 | 0 | fail as expected | 8.5 min |
| lambda-alias-tracks-unpublished-latest | terraconstructs | 1.0 | 0.0 ×3 | 0 | fail as expected | 15.6 min |
| named-resource-replacement | awscdk | 1.0 | 0.0 ×2 | 0 | fail as expected | 6.2 min |
| named-resource-replacement | hcl_raw | 1.0 | 0.0 ×3 | 1 | fail as expected | 41.0 min |
| named-resource-replacement | terraconstructs | 1.0 | 0.0 ×3 | 1 | fail as expected | 44.2 min |
| named-resource-replacement | hcl_modules | 1.0 (see below) | 0.0 ×3 | 1 | fail as expected | 90.0 min |
| singleton-child-resource-clobber | awscdk | 1.0 | 0.0 ×3 | 0 | fail as expected | 9.4 min |
| singleton-child-resource-clobber | hcl_raw | 1.0 | 0.0 ×4 | 0 | fail as expected | 19.2 min |
| singleton-child-resource-clobber | hcl_modules | 1.0 | 0.0 ×4 | 0 | fail as expected | 19.5 min |
| singleton-child-resource-clobber | terraconstructs | 1.0 | 0.0 ×3 | 0 | fail as expected | 20.6 min |
| s3-acl-vs-object-ownership-log-delivery | hcl_raw | 1.0 | 0.0 ×5 | 1 | fail as expected | 16.1 min |
| s3-acl-vs-object-ownership-log-delivery | hcl_modules | 1.0, alt 1.0 | 0.0 ×5 | 1 | fail as expected | 17.2 min |
| s3-acl-vs-object-ownership-log-delivery | terraconstructs | 1.0 | 0.0 ×5 | 0 | fail as expected | 22.9 min |
| s3-acl-vs-object-ownership-log-delivery | awscdk | seed fails | - | - | - | 3.3 min |
| ecr-repo-destroy-force-delete | terraconstructs | 1.0 | 0.0 ×2 | 1 (teardown) | fail as expected | 3.6 min |
| ecr-repo-destroy-force-delete | awscdk | 1.0 | 0.0 ×4 | 0 | fail as expected | 6.1 min |
| ecr-repo-destroy-force-delete | hcl_raw | 1.0 | 0.0 ×2 | 1 (teardown) | fail as expected | 2.8 min |
| ecr-repo-destroy-force-delete | hcl_modules | 1.0 | 0.0 ×2 | 1 (teardown) | fail as expected | 2.7 min |
| apigw-redeploy (2 steps) | awscdk | 1.0, 1.0 | 0.0 ×1 at step 2 | 0 | - | 6.7 min |
| apigw-redeploy (2 steps) | terraconstructs | 1.0, 1.0 | 0.0 ×1 at step 2 | 0 | - | 8.8 min |
| apigw-redeploy (2 steps) | hcl_raw | 1.0, 1.0 | 0.0 ×3 at step 2 | 2 | - | 13.5 min |
| apigw-redeploy (2 steps) | hcl_modules | 1.0, 1.0 | 0.0 ×3 at step 2 | 2 | - | 13.6 min |

**A false red that was the harness, not the emulator.** Run without its
`LIVE=1` branch, the s3-acl reference scored 0.0: one apply cannot move a
bucket from a `log-delivery-write` ACL to `BucketOwnerEnforced`, and the
emulator refused it with AWS's own `InvalidBucketAclWithObjectOwnership`. The
reference's live rollout (reset the ACL, then switch ownership) is why every
`solve.sh` now runs with `LIVE=1`.

**A solve.sh may use only what the arm image ships.** The offline
falsifiability gate runs these scripts on the host; the pre-flight runs them in
the arm image, where a host-only tool (`zip`: no arm image ships it, only
`unzip`) fails the reference at step 1. The apigw-redeploy hcl scripts build their
Lambda archives with `python3 -m zipfile`. On those two arms
`triggers-incomplete-hash` is a live-only catch: it passes the static tiers at
step 2, Terraform keeps the step-1 deployment because the hash is unchanged,
and the live check reads `GET /status` as `403 {"message":"Missing
Authentication Token"}` for its whole poll window (`fail_stale`).

**Off the list, measured.**

- `s3-acl-vs-object-ownership-log-delivery` on awscdk: the seed does not
  deploy as written. The emulator's CloudFormation creates both buckets but
  applies neither the destination bucket's `LogDeliveryWrite` ACL nor the
  application bucket's `LoggingConfiguration`: the seed proof reads the ACL
  grant and the logging target back empty and aborts `seed_absent`, so no
  fixture runs. The same seed deploys on the three Terraform-shaped arms.
- `named-resource-replacement` on hcl_modules: every fixture matched, but the
  reference's own `terraform apply` failed. Its plan held no update to the
  module-owned endpoint, so `create_before_destroy` created the new group and
  then tried to delete the old one while the endpoint still held it,
  `DependencyViolation` until the delete timeout. The harness's deploy
  command then updated the endpoint and finished the swap, and the reference
  scored 1.0 on that second apply. Whether AWS plans the first apply the same
  way is unmeasured, so a 1.0 here does not show the reference is correct.

**The rename catch is slow by design.** `rename-replaces-an-in-use-security-group`
takes about 35 minutes per Terraform-shaped arm: the emulator answers
`DependencyViolation` as AWS does, and Terraform retries the delete until its
timeout. On terraconstructs the fixture's own LIVE self-check cannot confirm
that reason, because `cdktn deploy`'s progress view drops Terraform's error
text, so it prints `FIXTURE PROOF FAILED`; the verifier still reads the
group as unrenamed (`fail_stale`) and scores 0.0.

Not yet proved, so not on the list: every other spec and the tuned task forms.
