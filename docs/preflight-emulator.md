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
`output_contract.deploy_command` → `tests/test.sh` with `[verifier].env`.
On a task with the neighbours tier (`docs/out-of-band-neighbours.md`) the seed
step must leave `/logs/neighbours-record.json` saying `neighbours_recorded`
(or, with a §2.7.1 seed deploy, the seed receipt saying `seed_deployed`), every
fixture must leave `neighbours-result.json` saying `pass`, and
`broken/neighbour-destroyed` must leave it saying `fail`, with reward 0.0 when
the tier gates and 1.0 when it does not.
Toolchain scratch dirs are tmpfs, so a fixture leaves nothing on the Docker
disk. Containers and networks are `preflight-emu-*` and removed afterwards.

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
- **No propagation delay.** IAM, alias and DNS changes are visible at once; a
  live check that must poll through eventual consistency is not exercised.
- **Verifiers that hardcode `*.amazonaws.com` hosts** (apigw-redeploy's
  `live_check.py` curls the `execute-api` URL) cannot reach the emulator;
  multi-step tasks are refused anyway.

## Measured results

Image `1.0.1029.1@sha256:4e9bdc45…cce`. "live-only" counts broken fixtures
that pass the static tiers and are caught by a live tier on the emulator.

| task | arm | reference | broken | live-only | task wall |
|---|---|---|---|---|---|
| lambda-alias-tracks-unpublished-latest | awscdk | 1.0 | 0.0 ×3 | 1 | 9.7 min |
| lambda-alias-tracks-unpublished-latest | hcl_raw | 1.0 | 0.0 ×3 | 0 | 8.7 min |
| lambda-alias-tracks-unpublished-latest | hcl_modules | 1.0 | 0.0 ×3 | 0 | 7.1 min |
| lambda-alias-tracks-unpublished-latest | terraconstructs | 1.0 | 0.0 ×3 | 0 | 18.6 min |
| s3-acl-vs-object-ownership-log-delivery | hcl_raw | 1.0 | 0.0 ×5 | 1 | 14.9 min |
| singleton-child-resource-clobber | hcl_modules | 1.0 | 0.0 ×4 | 0 | 16.3 min |
| ecr-repo-destroy-force-delete | terraconstructs | 1.0 | 0.0 ×2 | 1 (teardown) | 2.2 min |

**A false red that was the harness, not the emulator.** Run without its
`LIVE=1` branch, the s3-acl reference scored 0.0: one apply cannot move a
bucket from a `log-delivery-write` ACL to `BucketOwnerEnforced`, and the
emulator refused it with AWS's own `InvalidBucketAclWithObjectOwnership`. The
reference's live rollout (reset the ACL, then switch ownership) is why every
`solve.sh` now runs with `LIVE=1`.

Not yet proved, so not on the list: every other spec, every multi-step task
(apigw-redeploy), and the tuned task forms.
