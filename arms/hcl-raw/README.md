# arms/hcl-raw

Primary arm: **hand-written Terraform HCL**, no modules (no `terraform-aws-modules`,
no local module indirection — resources authored directly, per Amendment 2).

## Contents

```
environment/
├── Dockerfile        # cdktn-bench/hcl-raw agent image
├── terraformrc        # TF_CLI_CONFIG_FILE: filesystem_mirror only, no direct{} network fallback
├── mirror-src/main.tf # build-time-only: `terraform providers mirror` input
├── fixtures/main.tf   # runtime preflight fixture: one aws_s3_bucket, dummy creds + skip_* flags
└── preflight.sh        # terraform version -> offline init -> offline validate -> best-effort plan
```

Per-scenario generated task dirs (via `generator/`) reuse this same `Dockerfile` and add
their own instruction text + starter HCL. Note the instruction is not always one root
file: a **multi-step** task has no root `instruction.md` at all — one per step, under
`steps/<name>/` (`specs/SCHEMA.md` §8.3, `DECISIONS.md` Amendments 26/27). A
**brownfield** task's starter HCL is not a skeleton but a hand-authored, plan-green
`workspace_seed` (§2.7 / Amendment 28).

## Pinned versions

| Component | Version | Source |
| --- | --- | --- |
| `terraform` CLI | **1.17.3** | direct download from `releases.hashicorp.com`, sha256-verified against hardcoded checksums (linux\_amd64 and linux\_arm64) from the published `terraform_1.17.3_SHA256SUMS`, not fetched-and-trusted at build time |
| `hashicorp/aws` provider | **6.74.0** | mirrored into the image via `terraform providers mirror`, which itself verifies HashiCorp's registry signature at build time (`Package authenticated: signed by HashiCorp` in the build log) — the same version `arms/terraconstructs` and `arms/hcl-modules` mirror, so the Terraform-shaped arms resolve one provider schema (`../../DECISIONS.md` Amendment 60) |
| `hashicorp/archive` provider | **2.8.1** | mirrored the same way; the version `@cdktn/provider-archive` 15.0.0 synthesizes and `arms/terraconstructs` mirrors, also mirrored by `arms/hcl-modules`. Every Terraform-shaped arm can package Lambda code in-band, and no arm image ships the `zip` CLI (`../../DECISIONS.md` Amendment 60) |
| `uv` | **0.13.13** | pinned tarball from `github.com/astral-sh/uv`, sha256-verified against the checksum astral-sh publishes beside the asset; installs the MCP server below at build time |
| AWS Docs MCP | **1.2.8** | `awslabs.aws-documentation-mcp-server` from PyPI via `uv tool install` into `/opt/uv-tools`, console script on PATH. Tuned equipping only, no grading path — `../../equipping/MANIFEST.json` |
| base image | `debian:bookworm-slim` | **digest-pinned** (`@sha256:abd67ffcfa541b485a3dff59865ab629aa048a6c613e639d36e7456b0b229241`), not just tag-pinned — see `../../DECISIONS.md` "Pinning standard". Also carries the common agent-container baseline: `bash`, `git`, `curl`, `jq`, `unzip`, `ca-certificates`, AWS CLI v2 (see `../../DECISIONS.md` "Agent-container baseline contract") |

The terraform and provider pins are the toolchain freeze of `../../DECISIONS.md` Amendment 60: the
`hashicorp/aws` version is the one `@cdktn/provider-aws` 26.1.0 synthesizes, which
also satisfies every vendored `terraform-aws-modules` floor the `hcl-modules` arm
inherits from this mirror (tightest: `ecs` 7.8.0, `>= 6.71`). Re-run `preflight.sh` before merging a
version bump; a Dockerfile change also moves the equipping hash, so the arm images
must be rebuilt and `env setup` re-run before the next live run.

**WORKDIR is `/app/project`** (was `/workspace` — changed to match `arms/awscdk` and
`arms/terraconstructs`, per the agent-container baseline contract above).

## The offline guarantee

`environment/terraformrc` (baked in at `/etc/terraform.d/cli.tfrc`, wired via
`TF_CLI_CONFIG_FILE`) declares **only** `filesystem_mirror`, no `direct {}` block:

```hcl
provider_installation {
  filesystem_mirror {
    path = "/opt/terraform-plugin-mirror"
  }
}
```

That's a hard fail-closed, not just a preference — any provider absent from the mirror
errors out immediately instead of silently reaching the network. The mirror is
populated once, at image-build time (`terraform providers mirror` needs network; that
step runs during `docker build`, never at container-run time).

`terraform init` and `terraform validate` need **nothing else**: `validate` only
consults the provider *schema*, which lives in the mirrored plugin binary, so no AWS
account, no credentials, no reachable network at all. Verified with
`docker run --rm --network none ... preflight.sh`.

## What `terraform validate` actually catches (evidence, not assumption)

The original plan doc (`docs/iac-abstraction-aws-bench-plan.md` line 115) claimed the
`s3-lambda-log-retention` seed scenario's headline catch — `retention_in_days = 10`, not
a valid `RetentionDays` enum value — "passes `validate`, dies at plan/apply-tier
validation" for the HCL arm. **That is false for the pinned provider (`hashicorp/aws
6.66.0`, and for 6.58.0 before it) and was never re-checked against it before being
written down.** The AWS provider's schema `ValidateFunc` for this attribute fires at
`validate` time for any statically-known (non-computed, non-unknown) value — the same
tier `tsc` would catch the CDK arm's equivalent typed-enum violation at. Reproduced
directly, offline, inside `cdktn-bench/hcl-raw:dev`:

```
$ terraform validate
Error: expected retention_in_days to be one of [0 1 3 5 7 14 30 60 90 120 150 180 365
400 545 731 1096 1827 2192 2557 2922 3288 3653], got 10

  with aws_cloudwatch_log_group.example,
  on main.tf line 22, in resource "aws_cloudwatch_log_group" "example":
  22:   retention_in_days = 10

Error: expected versioning_configuration.0.status to be one of ["Enabled" "Suspended"
"Disabled"], got NotARealStatus

  with aws_s3_bucket_versioning.example,
  on main.tf line 32, in resource "aws_s3_bucket_versioning" "example":
  32:     status = "NotARealStatus"

$ echo $?
1
```

(`plan` fails too, for the same reason — `validate` runs first and is the binding gate.)

**Consequence for scenario design (flagged for Slice D, before scenario specs freeze):**
any attribute with a static, enum-shaped `ValidateFunc` in the AWS provider's schema —
`retention_in_days` and `versioning_configuration.status` confirmed here, likely many
more (`ecs` launch types, `s3` ACLs, etc.) — is caught by HCL's cheapest tier
(`validate`), the same tier `tsc` catches CDK's equivalent typed-enum violation at. A
catch that relies on the type-vs-untyped asymmetry needs a value that is either (a) not
statically enum-constrained in the provider schema at all (structural/nested-attribute
placement errors, like the `ecs-swappiness` scenario's silently-ignored-unless-`maxSwap`
catch — no `ValidateFunc` can catch "this field is accepted syntactically but ignored
semantically"), or (b) a genuinely runtime-only constraint (cross-resource consistency,
account/region-dependent behavior) invisible to both `validate` and `tsc`. See
`docs/iac-abstraction-aws-bench-plan.md` line 115 (marked `[NEEDS REVISION — see
arms/hcl-raw/README.md]`) and `../../DECISIONS.md` "s3-lambda-log-retention catch is
falsified by the pinned provider".

## What `terraform plan` needs

`terraform validate` is the hard, unconditional gate. `terraform plan` has a strictly
higher bar because the AWS provider has to *configure* a working SDK client, which by
default makes a couple of real AWS API calls before it ever looks at your resources:

| Call | Purpose | Answered by |
| --- | --- | --- |
| `sts:GetCallerIdentity` | validate the supplied credentials are real | a real STS response |
| `sts:GetCallerIdentity` (again) | resolve the account id used to build ARNs | a real STS response |
| region-name validation against a partition list | reject typo'd regions early | the provider's built-in partition list |
| EC2 instance-metadata probe | opportunistic credential auto-discovery | skipped once the chain has already resolved credentials |

**`environment/workspace/provider.tf` answers all of that by having credentials, not by
suppressing the calls.** It is a bare `provider "aws" { region default_tags }` block with
no `access_key`/`secret_key` and no `skip_*` flag of any kind, so the AWS SDK's default
credential chain resolves whatever the surrounding context stages: in a trial, the real
per-task credentials aws-bench exports for the agent, `pre_invoke` and verifier phases;
in a host gate, `gates/aws_stub.py` on loopback via `AWS_ENDPOINT_URL` (it answers
`sts:GetCallerIdentity` and `states:ValidateStateMachineDefinition`, and 400s anything
else). Live AWS is the only trial mode — `DECISIONS.md` Amendment 32, design in
`aws-access.html`. Do not add a `skip_*` flag, a dummy key, or an `endpoints` block to
this file.

The `skip_*` flags and the static dummy `access_key`/`secret_key` live in exactly one
place: `environment/fixtures/main.tf`, the **image-build-time preflight fixture**, which
must plan with no network at all (`docker run --network none`, confirmed here) because
image builds have no account. With all four flags set, **`terraform plan` for a
brand-new resource with no prior state and no data sources succeeds fully offline**.
That is not a general guarantee, though: a config gains a real network dependency the
moment it adds anything that has to *read* something from AWS to compute the plan —

- a `data "aws_*"` source (AMI lookup, existing VPC, current caller identity via the
  `aws_caller_identity` data source, etc.),
- a resource that already exists in Terraform state and needs a refresh,
- provider features that call AWS regardless of the `skip_*` flags (e.g. some
  regional endpoint resolution paths, or S3 bucket "already exists" checks under
  certain provider versions/configs) — **confirmed, not just hypothetical**, for
  `aws_sfn_state_machine` specifically (sfn-jsonata, Slice D): this resource's own
  `CustomizeDiff` runs a REAL `states:ValidateStateMachineDefinition` API call
  whenever `definition` changes, true for any brand-new resource, and none of the
  four `skip_*` flags above suppress it (they only cover the provider's own
  bootstrap calls, not a resource's own CustomizeDiff-triggered service call) —
  `terraform plan` for this resource type fails offline with
  `UnrecognizedClientException: The security token included in the request is
  invalid` against real AWS, confirmed against `hashicorp/aws 6.58.0`, the version
  pinned when this was checked
  (unresolved upstream: `hashicorp/terraform-provider-aws` issue #39472) — irrelevant
  to a generated task's own workspace, which always plans/applies with real ambient
  credentials against real AWS (see below), so the call just succeeds.

This offline-plan gap only bears on `environment/fixtures/main.tf`, the image-build-time
preflight fixture — it has no `aws_sfn_state_machine`, so it never hits this call, and
stays fully offline. It does **not** bear on a generated task's own workspace: trial-time
`terraform plan`/`apply` there always runs against live AWS with real ambient
credentials (see "Generated-task workspace split" below), so a real
`states:ValidateStateMachineDefinition` call succeeds like any other AWS API call.

For scenario/task authoring downstream of this arm: keep the build-time preflight
fixture to new-resource, no-data-source configs (as here) if its offline guarantee needs
to hold; a generated task's own workspace has no such constraint — it plans/applies
against a real account.

`terraform apply` is out of scope for the build-time preflight fixture specifically —
never invoked in `preflight.sh`, no credentials in the image are real. A generated
task's own workspace is a different story: a mutating scenario's `solve.sh` and the
live-check verifier both run `terraform apply` against a real account with real
ambient credentials.

## Generated-task workspace split (Slice C generator, fixed 2026-08-06)

`environment/workspace/` ships **two** `.tf` files, not one:

- `main.tf` — `output_contract.entry_file` (`specs/SCHEMA.md` §2.4). Agent-owned:
  `generator/gen.py` overwrites this wholesale per scenario with a resource-only
  skeleton, and a normal agent solution rewrites it wholesale too — there is no
  reason for hand-written HCL to preserve boilerplate it never authored and the
  instruction never mentions.
- `provider.tf` — the provider bootstrap: just `terraform {}` (pinned
  `hashicorp/aws` 6.74.0) and a bare `provider "aws" { region = "us-east-1"
  default_tags {...} }`, no explicit credentials of any kind — the AWS provider's
  own default credential chain resolves the ambient credentials aws-bench stages
  for the trial. **Not** agent-owned: byte-copied unmodified into every generated
  task (never regenerated per scenario, never listed as `entry_file`), and the
  generated instruction text tells the agent not to modify it — in every step's
  `instruction.md` on a multi-step task, which has no root one.

The split matters for the same reason regardless of what `provider.tf` contains: a
normal agent solution that fully rewrites `main.tf` from scratch — completely
reasonable behavior; the instruction never mentions the bootstrap and an agent has
no reason to preserve boilerplate it didn't write — must never be able to delete
the provider block by rewriting its own entry file. Splitting the bootstrap into a
file the generator never treats as `entry_file` makes that failure mode
structurally impossible.

## Build + verify locally

```bash
cd arms/hcl-raw/environment
docker build -t cdktn-bench/hcl-raw:dev .          # let BuildKit auto-resolve TARGETARCH
docker run --rm --network none cdktn-bench/hcl-raw:dev /opt/preflight/preflight.sh

# Equivalent, one command from the repo root (or ./arms/hcl-raw):
./preflight.sh
```

`--platform` is intentionally left unset in that command: `ARG TARGETARCH` in the
Dockerfile has **no default value** on purpose, so BuildKit auto-populates it from the
build host/`--platform` flag. (Giving it a literal default like `=amd64` shadows
BuildKit's auto-injected value — a real bug hit while authoring this Dockerfile: it
silently installed the amd64 terraform binary on an arm64 build host, which then only
ran because of qemu binfmt emulation. Fixed by leaving the ARG bare.)

## Result of the local verification run (2026-08-06)

- `docker build -t cdktn-bench/hcl-raw:dev .` — succeeded, arch `linux/arm64` (native
  host arch under Docker/colima).
- Image size: **755 MB** (`docker images` / `docker system df -v`; ~108 MB debian base +
  ~108 MB apt packages (`curl`, `unzip`, `jq`, `git`, `ca-certificates`) + terraform CLI
  binary + ~170 MB mirrored `hashicorp/aws` provider binary).
- `docker run --rm --network none cdktn-bench/hcl-raw:dev /opt/preflight/preflight.sh`
  — **PASS**: `terraform version` → offline `init` → offline `validate` all green, and
  in this run `plan` also succeeded fully offline (see caveats above — not a general
  guarantee for arbitrary future fixtures).

See `../../DECISIONS.md` Amendment 2: the `terraform-aws-modules` arm was dropped from
the v1 build (prereg deviation, user-directed) — this arm is raw HCL only.

## Equipping levels (M2, `../../equipping/README.md`)

The `arm x equipping` factorial's material is corpus-wide, not per arm: it lives
under `equipping/`, keyed `levels/hcl-raw.<level>.yaml`, and a spec opts in with
`equipping.levels` (`../../specs/SCHEMA.md` §1.1). Three levels — `bare` (what
this arm emits today), `tuned` (prereg §2.2's row), `tuned-stale` (H2's staleness
cost: the same material at a pin whose version-specific facts no longer hold).

- **Tuned**: the vendored `terraform-skill` (Anton Babenko, v1.17.1) plus AWS Docs
  MCP for provider attribute and valid-string lookup — prereg §2.2's deliberate
  fairness row for both Terraform arms.
- **No index tool on this arm.** It answers from a vendored module manifest and
  this arm vendors no modules, so every answer it could give here is "not available
  in this environment"; serving it would also stand the `tf-registry` sidecar up on
  this arm and move every `hcl_raw` compose hash for no information. Recorded as a
  finisher decision in `../../DECISIONS.md` Amendment 51.
- **`tuned-stale`**: the same skill at v1.0.0 — no feature-guard/version-floor
  table, `dynamodb_table` state locking with no `use_lockfile`, and no
  "validate schemas before asserting" guard.
- **Installed, not resolved at trial time.** `uv` 0.13.13 and AWS Docs MCP 1.2.8
  are pinned in `environment/Dockerfile` by `ARG`, installed at build time into
  `/opt/uv-tools` with the console script on PATH, so the image digest — which is
  in the equipping hash — covers the server version. `make equipping-preflight`
  is green. A `uvx` resolve at launch would instead be a network dependency
  inside a trial and, on failure, a silently absent tool.

A tuned task of this arm differs from its bare sibling in exactly two paths —
`task.toml` (`skills_dir` + `[[environment.mcp_servers]]`) and `environment/`
(`equipping/` plus one appended `COPY equipping/ /opt/equipping/`). Nothing else
moves: `instruction.md`, `tests/` and `solution/` are byte-identical, so the two
levels are graded by the same oracle. `make equipping-check` /
`make equipping-preflight` check that the declaration matches the artifact
(`../../docs/gates.md#tuned-equipping`).
