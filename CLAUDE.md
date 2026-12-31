# cdktn-bench — working notes for agents

Repo-specific guidance. See `README.md` for what the benchmark is, `DECISIONS.md`
for the append-only amendment log (the pre-registration discipline), and
`docs/adding-scenarios.md` for how to add a scenario.

## Turn budget (monitor & trim)

`scripts/run-bench.sh` sets `MAX_ITERS` → Claude Code's `--max-turns`. **Default is
`100`** (raised from 8 on 2026-08-13, Amendment 22).

- `--max-turns` counts **agent steps**, not the pre-registration's feedback
  **cycles**. One cycle (author → deploy → read error → amend) is many steps;
  a live scenario's steps include minutes-long `terraform apply` / `cdk deploy`.
  8 was far too tight — the first live trial hit `error_max_turns` at 8.
- `MAX_TOKENS` (pilot-set, currently unset) is the **real censoring budget**.
  `--max-turns` is a runaway backstop, not the headline cap.
- **Monitor:** after runs, check `agent_result` / trajectory `num_turns` per
  scenario. If a scenario reliably finishes well under 100, **trim toward 50**
  (start large, tighten with evidence — don't guess low). Static scenarios need
  far fewer turns than live ones; consider a per-scenario override before a
  blanket cut.
- Override per run: `MAX_ITERS=<n> ./scripts/run-bench.sh …` or `--max-iters <n>`.

## Writing agent prompts (quick reference)

Full rules: `docs/adding-scenarios.md` §1 item 3a. The short form:

- A prompt is a **ticket**, not a spec. Goal + what "done" means. Nothing else.
- **Never** add a constraint that exists only to force the shape the oracle
  expects ("each route is its own resource and method..." — the
  `apigw-openapi` cautionary example). If two working shapes exist, fix the
  **oracle** (behavioralize it) or add at most **one in-world sentence** —
  never a list of what not to do.
- **Never** mention grading, tiers, or the verifier. **Never** coach around a
  toolchain's gaps ("if your toolchain requires a code archive...") — that
  discovery *is* the arm differential being measured.
- Seeded files get **path + one line**, no usage instructions — and must not
  bias an implementation shape (a machine-readable `openapi.json` demands
  body-import; a PRD-voice markdown design doc does not). Either the nudged
  shape is oracle-accepted, or the artifact changes.
- Every accepted shape costs a reference solution + broken fixtures. Prefer a
  **behavioural** oracle over widening structural asserts shape by shape.

## Multi-step scenarios (quick reference)

- The runner is **`cdktn-bench`**, not `aws-bench` (`scripts/run-bench.sh`
  execs it; Amendment 27). Superset CLI — same flags — whose only difference is
  that a `task.toml` declaring `[[steps]]` builds a `CdktnMultiStepTrial`
  instead of hitting upstream's `NotImplementedError`. Stepless tasks take the
  untouched single-step path.
- A scenario decomposes into steps via a spec-level `steps:` list
  (`specs/SCHEMA.md` §2.6). **The rule: a step-1 prompt must contain no hint of
  step 2's intent** — no "then modify", no route/arg the later step introduces,
  not even in a per-arm `language_line`. See
  `docs/prompt-decomposition-audit.md`; the deny-list is enforced by
  `generator/tests/test_multistep_emission.py`.
- **The rule has two surfaces, not one.** `environment/` is `COPY`'d into the
  agent image, so the skeleton files are prompt surface too. A multi-step spec
  must declare `workspace_title` (`specs/SCHEMA.md` §0.1) — a step-1-safe
  header — because the scenario `title` describes the whole arc and used to be
  stamped into the agent's own `main.tf` line 1 (Amendment 27 §5.1).
- **Identity separation — operator-facing vs agent-visible.** The spec `id`
  and `title` are operator-facing and **may name the pitfall**; the agent must
  never see either. `workspace_title` intercepts the header, and
  **`workspace_id`** intercepts the id where it would otherwise reach the agent
  through workspace/stack/module naming under `environment/`. Same rule, one
  layer down; field contract and emitter sites in `specs/SCHEMA.md` §0.1.
  Trap detail belongs in spec YAML comments, `task.toml [metadata]`,
  `solution/**`, `DECISIONS.md` and `docs/` — all host-side, never uploaded —
  and **never** under `environment/` or in any `instruction.md`.
- Every step's oracle lives in `steps/<name>/tests/`. The **shared root
  `tests/` must stay oracle-free** (Harbor uploads it at every step's
  verification, so step-specific material there is readable in a later step's
  agent phase). A multi-step task has **no root `instruction.md`**.
- `apigw-redeploy` is multi-step. Its single-step results (2026-08-13,
  `docs/live-results.md`) are a **different scenario form** and must never be
  pooled with multi-step-form results (Amendment 27 §2).

## Brownfield / poisoned workspaces (quick reference)

- A spec with a `workspace_seed` block (`specs/SCHEMA.md` §2.7, DECISIONS.md
  Amendment 28) is **brownfield**: its `entry_file` ships hand-authored,
  plan-green, already-deployed config instead of §2.4's empty skeleton, and the
  prompt is a change request against it. `named-resource-replacement` is the
  single-step one; `sg-inline-vs-standalone-rules` is brownfield and
  multi-step (its own stratum, DECISIONS.md Amendment 63, DRAFT).
- **A brownfield spec must declare `workspace_title` too** (`SCHEMA.md` §0.1) —
  the *same* requirement as multi-step, for the same reason. A brownfield
  `title` names the change and usually the trapped property with it; stamped
  into `bin/app.ts`/`main.ts` it leaked on two arms and not on the third, whose
  entry file IS the seed. Header must say only what the workspace already *is*
  ("Internal services network"). Scanned as emitted bytes by
  `test_workspace_seed.py::TestBrownfieldPromptSurface`.
- **Read every byte the Dockerfile COPYs, not just the files you wrote.** The
  leak above survived a hostile self-check scoped to "the seed and the
  instruction" (Amendment 28 §3 rule 7).
- **The seed is prompt surface** — same rule, same reason as the skeleton header
  (Amendment 27 §5.1). No `TODO`/`NOTE:`/`careful`, no generator banner, and
  above all no comment naming the mechanism that fixes the trap. Tripwired by
  `spec_model._seed_comment_violations`; the real rule is review-time.
- The seed is **writable** (`0o644`) — it is the file the agent is asked to
  change. `seeded_files` (§2.5) are the opposite: `0o444` reference inputs.
- `make seed-parity SPEC=…` runs the real toolchain against the generated,
  **un-overlaid** workspace on every arm and resolves `seed_asserts` against
  what it produces. Equivalence = declared behavioural facts + seed-plans-green,
  explicitly **not** resource-count parity. Wired per spec into `make ci`.
- **Brownfield tokens-to-green is a separate stratum** — never pooled with
  greenfield rows (Amendment 28 §6, extending Amendments 23/26/27).
- `NODE_OPTIONS` is set in some shells and breaks `npm ci` inside the gates —
  run the toolchain gates as `env -u NODE_OPTIONS uv run python …` if `npm ci`
  dies with `Cannot find module '…/restore-node-options.cjs'`.

## Live runs (quick reference)

- Credentials: `aws-vault exec --no-session tcons-mgmt -- …` (management account;
  the runner assumes `OrganizationAccountAccessRole` into the seven shard accounts,
  see the shard note below). Keychain may prompt — an operator must unlock it.
- The `aws` CLI is run via **mise**, never brew: `mise x aws@latest -- aws …`.
- colima needs `TMPDIR=$HOME/.awsbench-tmp` (bind mounts under `/var/folders`
  aren't shared into the VM); the `docker compose` plugin must be installed.
- Task filters match the **task directory basename** (`--include-task-name
  apigw-redeploy-hcl-raw`), not the registry `name` or `task.toml` name.
- Mutating tasks trigger the framework reset (~8.5 min) automatically — do **not**
  hand-write teardown (Amendments 17/18); `scenarios/anchor/reset/reset.sh` was
  removed as redundant.
- The bench runs on seven scenario shards (`anchor`, `anchor-1..6`), one member
  account each, all in OU `cdktn-anchor`; read-only specs and smoke live on
  `anchor`, each mutating spec's arms on different shards
  (`generator/shards.toml`, DECISIONS.md Amendments 33 and 73, the latter DRAFT).
  The dealing is uneven: only the account pool (`CDKTN_BENCH_ACCOUNT_POOL`,
  docs/runner.md "Scheduling") puts all six mutating accounts to full use.
  After changing anything under `scenarios/anchor/**`, run `make shards` and re-run `env setup` for all
  shards, or resets fail with a scenario-source-hash mismatch. Arm images need
  `make build-arms` after `arms/**` changes, which moves the equipping hash.
- **Amendments 26/27 (multi-step), 28 (brownfield), 32 (live-only AWS
  access), 33 (one member account per scenario shard), 34 (tier 0.5 retired; the `sfn-jsonata`
  JSONata check is a live `states:TestState` call from the verifier), 36
  (`scenario_form` on every row), 37 (the teardown tier), 38 (agent commands
  run in the foreground; deploy counts as toolchain evidence), 39
  (`grading-proof` accepts a live-tier proof), 40 (the gate stub is an
  assumed-role identity answering `iam:GetRole`), 41 (a catch may be
  predicted at the teardown tier; first gating teardown), 43 (tier 0 is
  graded by a generated Python driver over the jq filters; jq pinned by sha256),
  44 (the whole per-task verifier is generated Python; the two `.sh`
  files are shims), 45 (OPA/Rego grades tier 1 on every arm; cfn-guard is
  retired from the oracle and kept as an arm capability) and 47 (equipping hash
  scheme 2: Harbor's own `task.toml [environment]` MCP/skills declarations and
  `environment/docker-compose.yaml` are in the hash), 48 (`arms/hcl-raw`
  mirrors one pinned `hashicorp/aws`) and 46 (the `hcl_modules` arm, per-spec
  gated, served by the loopback registry sidecar) are ACCEPTED** (promotion
  runs for the harness-changing ones under `jobs/amend3*-promotion`).
  Rows produced under them are publishable within
  their own stratum. Any new amendment that changes the harness re-enters
  DRAFT until its own first live run.
- **Toolchain pins (Amendments 60 and 67, DRAFT):** terraform 1.17.3 and
  `hashicorp/aws` 6.74.0 on all three Terraform-shaped arms (the version
  `@cdktn/provider-aws` 26.1.0 synthesizes, so no per-arm provider split),
  `hashicorp/archive` 2.8.1 mirrored on the same three (no arm image ships
  the `zip` CLI), aws-cdk 2.1149.0 / aws-cdk-lib 2.278.0, terraconstructs 0.4.2 on cdktn
  0.25.2 (its image mirrors every provider the library can emit except `kreuzwerker/docker`, Amendment 69, DRAFT), node 22.23.5, opa 1.23.1, jq 1.8.2. The arm Dockerfiles are the
  source of truth; a bump is a new amendment and `make build-arms`.
- **Another model (Amendment 74, DRAFT):** `scripts/run-bench.sh --model-endpoint
  URL --context-limit N --endpoint-label LABEL -m <served id>`, token in
  `CDKTN_MODEL_ENDPOINT_TOKEN` only. No Claude credential is forwarded, rows carry
  no `cost_usd`, and the URL, host and token never go into the repo, a label or a
  commit (`docs/runner.md`, "Model endpoint").
- Mutating scenarios run the agent as **`QALocalInvocationApplicationAdmin`**
  (`AdministratorAccess`) — aws-bench's own mutation-task model (Amendment 24).
  Both arms deploy with equal (admin) authority: hcl-raw via terraform, awscdk
  via the standard `cdk deploy` bootstrap path (admin can assume `cdk-hnb659fds-*`).
  Safety is the disposable account + region/role-protection SCPs + reset, not
  narrow IAM. The old bespoke `QADeployApplicationRole` is retired; do **not**
  reintroduce a per-scenario scoped deploy role (it causes fake agent failures
  and breaks arm parity — see Amendment 24).
- Harness seeding (seed deploys, out-of-band neighbours, step mutations) runs
  under its own role, **`QAPreInvokeApplicationAdmin`** (same policies as the
  admin agent role, assumable only from `OrganizationAccountAccessRole`;
  Amendment 66, DRAFT), never under the agent's. A spec that seeds must use the
  admin agent role.

## The bridge arm (quick reference)

- `arms/bridge` (Amendment 71, DRAFT, no image built yet): the agent writes
  awscdk's constructs, `npx cdk deploy` applies them with Terraform. Rules:
  `specs/SCHEMA.md` §1, "The bridge arm"; operator steps: `arms/bridge/README.md`.
- Its packages are git-ignored tarballs pinned by `arms/bridge/tarballs.manifest.json`.
  `make gen` removes them from a task; `scripts/bridge_tarballs.py stage` puts them
  back. Without them the host gates return rc 3 (SKIP), never a pass.
- Never run `terraform` inside `cdk.out/terraform/stacks/ScenarioStack`: a
  `.terraform` or lock file there makes the next `cdk deploy` or `destroy` refuse.
- Any report with a bridge number also prints `metrics/bridge_coverage.py`.

## AWS access (quick reference)

Full design: `aws-access.html`. Decision record: `DECISIONS.md` Amendment 32
(ACCEPTED 2026-08-28).

- **Live AWS is the only trial mode.** aws-bench already stages real
  credentials for every phase (agent, pre_invoke, verifier) on every task,
  read-only or mutating — `AWS_PROFILE` + a per-tag `~/.aws/credentials`. The
  workspace never re-encodes that: no `cdktn_bench_live` variable, no dummy
  `access_key`/`secret_key`, no `skip_*` flags, no loopback `endpoints`, no
  mock server, on any arm. `provider.tf`/`main.ts` are the same bytes in
  every mode because there is only one mode.
- **The stub lives only host-side.** Its consumers are exactly the checks
  that run `terraform plan`/`cdktn synth` off a real account:
  `gates/oracle_falsifiability.py`, `gates/grading_proof.py`, and
  `generator/check_reference_paths.py` — the last one being what `make
  seed-parity SPEC=…` (and `make ci`, per spec) drives, and the only host
  check that executes the **generated** `tests/static_tiers.sh`, whose `aws
  sts get-caller-identity` preflight it must satisfy through the stub rather
  than through an operator's ambient credentials.
  (`generator/check_parity.py` is a pure `instruction.md` prefix differ — it
  spawns no subprocess and needs no credentials at all.) They start
  `gates/aws_stub.py` once per gate process (prints `PORT=<n>` on stdout
  after binding `127.0.0.1:0`) and export `AWS_ENDPOINT_URL`,
  `AWS_ACCESS_KEY_ID`, `AWS_SECRET_ACCESS_KEY`, `AWS_REGION` for every
  toolchain subprocess. It answers exactly six operations
  (`sts:GetCallerIdentity` — as an assumed-role identity, the shape a live
  trial actually holds — plus `iam:GetRole` for the issuer of that identity,
  `ec2:DescribeAvailabilityZones`, `ec2:DescribeAccountAttributes` and
  `ec2:DescribeSubnets` for the bridge arm's `Fn::GetAZs`,
  and `states:ValidateStateMachineDefinition`) and logs anything else as `400
  UnsupportedOperation` rather than silently accepting it.
- **A credentials/network failure at trial time VOIDS the row.** The
  generated `static_tiers.sh` preflights `aws sts get-caller-identity` on
  both Terraform-shaped arms; on failure it writes
  `/logs/verifier/aws-unavailable` and exits via the `run_invalid` contract
  — never a `0.0`, which used to be indistinguishable from a wrong solution.
- Do **not** reintroduce a mode switch, an offline/dummy-credential branch,
  or a per-arm live env var anywhere in the generator or the toolchain — that
  is the exact defect Amendment 32 removes. If a host gate genuinely needs a
  further AWS operation, extend `gates/aws_stub.py`; do not reach for `floci`
  (evaluated and rejected for this — Amendment 32, Amendment 2) or re-add a
  workspace-level switch.

## Comments

Rules set by the owner on 2026-09-09; an opus "comment cleaner" pass applies
them to every change, and every diff leaves the comments around it better.

1. Comments are not journals. History lives in git; humans and agents reach it
   through blame. No dates, run ids, "previously", "finding X", "round N".
2. A comment adds information; it never re-explains the code below it.
3. A comment block on a single line of code is ideally 3 lines and is rewritten
   above 5. File headers are at most 20 lines; the rest moves to `docs/` and is
   referenced. Pydantic field descriptions in `generator/spec_model.py` are
   schema contracts and may run longer when every line states a constraint.
4. No opaque reference codes ("D1-5", "Slice D", "§7.1 paragraph 3"). State the
   meaning; an amendment may be cited only with its meaning alongside.

Keep the constraint, the enforcement point (test or gate) and the consequence
of breaking it. Generated files are never edited by hand: fix the generator
template and regenerate.

## Never

- Write AWS credentials to a file, or run boto/botocore at DEBUG (leaks session
  tokens to logs). Pipe assume-role output directly into the process env.
- Touch account `694710432912` (production website) or mutate `489592802338`.
- Hand-edit generated `tasks/**` — regenerate with `make gen` / `make gen-all`.
  The only hand-authored files under a task dir are `solution/**/solve.sh` and
  (when the spec declares `hand_authored`) `tests/live_check.py` — including
  their per-step `steps/<name>/…` equivalents. The generator is
  destructive-safe for exactly those and will hard-error rather than delete
  hand-authored content it finds somewhere it must not be.
  **One documented exception:** for a `workspace_seed` spec,
  `solution/broken/seed-unchanged/solve.sh` is **generator-owned** and is
  overwritten on every run (SCHEMA.md §2.7 / Amendment 28 §5). Its content is
  entirely mechanical — it writes nothing — and the one negative whose purpose
  is to be un-weakenable must not be hand-editable into a passing no-op.
