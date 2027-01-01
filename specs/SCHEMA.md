# Intent-spec YAML schema

One YAML file per scenario under `specs/<scenario-id>.yaml` (except the
generator-testing fixture at `specs/_toy/toy-ssm-parameter.yaml`, which is
never a benchmark scenario — see its header comment). `../generator/` reads
this file and is the **only** thing allowed to write into
`../tasks/<scenario-id>/{awscdk,hcl-raw,terraconstructs}/` and
`../oracles/**/<scenario-id>/`. Hand-editing generated output is a bug.

This document is the contract the generator (Slice C) and the seed-scenario
authors (Slice D) both code against. Companion example:
[`specs/_toy/toy-ssm-parameter.yaml`](_toy/toy-ssm-parameter.yaml) — read it
alongside this doc; every field below has a concrete instance there.

Design inputs: `docs/aws-bench-datasets-guide.md` §2/§6 (task anatomy, the
`create-eks-cluster` reference task), `docs/iac-abstraction-aws-bench-plan.md`
Phase 1 (generator, M2; seed-scenario table),
`iac-abstraction-benchmark-prereg.md` §3 (oracle tiers), §5 (catch taxonomy),
§6 (prompt parity), `DECISIONS.md` Amendment 2/3 (arm set, build-context
contract, the falsified-catch lesson).

---

## 0. Top-level shape

```yaml
id: <kebab-case scenario id>
title: <string>
workspace_title: <string>         # §0.1, required iff `steps:` or `workspace_seed:`
                                  #       is set, else forbidden
workspace_id: <kebab-case>        # §0.1, required iff `steps:` or `workspace_seed:`
                                  #       is set, else optional (defaults to `main-stack`)
agent_deny_vocab: [<string>, ...] # §0.1, optional, default []
difficulty: <1|2|3>
services: [<string>, ...]        # boto3 service ids, matches aws_services convention
arms: {...}                       # §1
instruction: {...}                # §2
seeded_files: [{...}, ...]        # §2.5, optional, default []
workspace_seed: {...}             # §2.7, optional, default null (BROWNFIELD)
catches: [{...}, ...]             # §3
oracle: {...}                     # §4
verifier: {...}                   # §5
provenance: {...}                 # §6
```

| Field | Type | Required | Notes |
|---|---|---|---|
| `id` | string | yes | Kebab-case, matches `^[a-z][a-z0-9-]*$`. Becomes the directory name under `tasks/`, `oracles/rego/`, `oracles/rego-cfn/`, and `oracles/<id>/` (§8). Must equal the spec's own filename stem (`specs/<id>.yaml`), enforced by the generator at load time — this is what lets the generator refuse to run against a renamed-but-not-moved file. |
| `title` | string | yes | Short human title, shown in any results viewer. Written to `task.toml [task] description` on a **single-step greenfield** spec; on a multi-step *or brownfield* spec that slot carries `workspace_title` instead and the full title moves to `task.toml [metadata] scenario_title` (both host-side metadata; the task dir itself is never uploaded to the agent). Not used in `instruction.md` — the instruction body is `instruction.shared_body`, not `title`. **Is** used as the skeleton header for a single-step greenfield spec — see §0.1. |
| `workspace_title` | string | **required iff `steps:` or `workspace_seed:` is set**; forbidden otherwise | The header comment stamped into each arm's skeleton entry file under `environment/`. §0.1. |
| `workspace_id` | string | **required iff `steps:` or `workspace_seed:` is set**; optional otherwise (defaults to `main-stack`) | The agent-visible scenario **name** — the NAME half of what `workspace_title` does for the SENTENCE half. Kebab-case, `^[a-z][a-z0-9-]*$` (it becomes a construct id and a synthesized stack *directory* name). §0.1. |
| `agent_deny_vocab` | list[string] | no, default `[]` | This scenario's own trap/foreshadowing vocabulary — plain substrings that must not reach its agent before it gets there on its own, checked on top of the global deny-list. §0.1. |
| `difficulty` | int, `1`–`3` | yes | 1 = single-resource, 2 = multi-resource wiring, 3 = cross-service (prereg §5 difficulty gradient). The generator maps this to `task.toml [metadata] complexity`: `1→Atomic, 2→Sequential, 3→Orchestrated` — a generator convention, not a spec field; do not add a `complexity` field to the spec. |
| `services` | list[string] | yes, ≥1 | boto3 service client ids (e.g. `ssm`, `iam`, `lambda`), lower-case. Written into every generated `task.toml [metadata] aws_services`. Purely descriptive in v1 (no live boto3 call ever validates against it — that upstream `test/aws_service_catalog.ts` check is aws-bench-datasets' own CI, not ours), but keep it accurate; a later live-check phase (§5) will care. |

### 0.1 `title` vs `workspace_title` — the skeleton header is agent-visible

The generator stamps a one-line header comment into every arm's generated
skeleton entry file, and into the awscdk app's CloudFormation stack
`description`:

| Arm | File | Site |
|---|---|---|
| awscdk | `environment/workspace/lib/scenario-stack.ts` | `generator/gen.py` `awscdk_stack_skeleton()` |
| awscdk | `environment/workspace/bin/app.ts` (`description:`) | `generator/gen.py` `awscdk_bin_app_ts()` |
| hcl_raw | `environment/workspace/main.tf` | `generator/gen.py` `hcl_raw_main_tf()` |
| terraconstructs | `environment/app/main.ts`, `environment/app/lib/scenario-stack.ts` | `generator/gen.py` `terraconstructs_main_ts()` / `terraconstructs_stack_skeleton()` |
| *(all arms)* | `task.toml [task] description` — **host-side only** | `generator/gen.py` `build_task_toml()` |

Everything under `environment/` is `COPY`'d into the agent image by the arm
Dockerfile, so **the header is the first thing the agent reads** — it is
prompt surface, not metadata. A scenario `title` legitimately describes the
whole arc (`"…: deploy, confirm, modify, re-deploy (day-2 iteration)"`); putting
that arc in the skeleton foreshadows step 2 exactly as loudly as the prompt
would, which Amendment 26 §7 rule 2 and
`docs/design/multistep-trial-investigation.md` §5 rule 2 forbid ("never place
later-step material in `environment/` — that IS the image the agent lives in").

**Two spec forms hit this, for the same reason with different content.**
A multi-step `title` describes the *arc*; a brownfield (§2.7) `title` describes
the *change*, and in practice names the very property of the shipped config that
carries the pitfall. The pilot's own first draft is the worked example — and it
shipped, and a verifier caught it:

> `title: "Rename an explicitly-named, in-use security group and roll it out"`

`explicitly-named` and `in-use` are exactly the two facts that
`named-resource-replacement`'s `seed_asserts` declare to be THE POISON, and
which §2.7 prompt rule 4 requires the agent to *discover from the configuration*.
Stamped through `workspace_header()` they landed in `bin/app.ts`'s CFN
`description` and `main.ts`'s header comment — two of three arms, because the
third arm's entry file *is* the seed and carries no generator header at all. So
the leak was also **arm-asymmetric**: two arms were handed a hint inside the
cross-arm comparison the scenario exists to measure.

Therefore:

- **Single-step greenfield spec:** `workspace_title` is *forbidden*; the header
  is `title`, byte-for-byte as before this field existed.
- **Multi-step spec:** `workspace_title` is *required* and is used instead. It
  must be terminal — describing only what step 1 is asked to build, implying no
  future change.
- **Brownfield spec (`workspace_seed:`, §2.7):** `workspace_title` is *required*
  and is used instead. It must describe only **what the workspace already is**
  (`"Internal services network"`), never what is about to change about it, why
  it is interesting, or any property of it the prompt is not allowed to state.

Making it required rather than defaulting (to `title`, or to `id`) forces the
author to *choose* a safe header instead of inheriting a leaking one by
omission — which is precisely how the brownfield leak above happened.

`task.toml [task] description` is the one **non**-`environment/` row in that
table, and it is defence in depth rather than a live leak: Harbor uploads no
task file into the agent environment (`harbor/trial/trial.py`), so `task.toml`
is host-side metadata read only by the publisher/registry. It uses
`workspace_header()` anyway, because it is the last generator-stamped copy of
the whole arc left inside the task dir and "it's only metadata" is exactly the
reasoning that put the arc into the agent's own `main.tf` (Amendment 27 §5.1).
The full title is not lost — a multi-step *or brownfield* task.toml carries it as
`[metadata] scenario_title`.

Enforced by `Spec._workspace_title_required_where_header_is_prompt_surface`
(spec load time) and, against the real emitted bytes, by two deny-list scans of
every file under a task's `environment/`:

- `generator/tests/test_multistep_emission.py::test_step_one_environment_leaks_nothing_about_step_two`
  — step-2 vocabulary, over each multi-step task;
- `generator/tests/test_workspace_seed.py::TestBrownfieldPromptSurface`
  — pitfall-mechanism vocabulary **plus a verbatim-`title` pin**, over *every*
  brownfield task and its `instruction.md`. The verbatim pin is the direct
  regression guard for the leak quoted above: it fails on the literal `title`
  string appearing anywhere the agent can read, independent of which words that
  title happens to contain, so it cannot rot as future brownfield specs invent
  new ways to describe their change.

#### 0.1.1 `id` vs `workspace_id` — the scenario NAME is agent-visible too

Everything above is about the header *sentence*. The same split is needed for
the *name*, and for exactly the same reason — a verifier found the second half
of the leak after the first half was fixed.

**The rule, in one sentence:**

> The spec **`id` is operator-facing and MAY name the pitfall**. Every name the
> **agent** can see must be named for the **current step's goal** only.

**The leak test, in one question:** *does this name reveal more than this step's
own prompt does?* If yes, it is a leak — whatever kind of thing it is (a title,
an id, a construct id, a directory).

`id` is a genuinely useful operator name: it is the spec filename, the `tasks/`
and `oracles/` directory name, the `task.toml [metadata]` key, the row label in
a results table. Naming the pitfall there is *correct*. But `id` was also
stamped into `environment/`, which is the agent's image:

| Site | Arm | Was |
|---|---|---|
| `environment/app/main.ts` — `new ScenarioStack(app, …)` construct id | terraconstructs | `spec.id` |
| `environment/app/main.ts` — `gridUUID` | terraconstructs | `spec.id` |
| `environment/preflight.sh` — `cdktf.out/stacks/<id>/` (×3), *also visible in the agent's own `npx cdktn synth` output* | terraconstructs | `spec.id` |
| skeleton/entry headers — `from specs/<id>.yaml`, `` `make gen SPEC=specs/<id>.yaml` `` | **all** | `spec.id` |

Two scenarios were shipping their own answer through those sites:

- **`named-resource-replacement`** — the id is not the change request ("rename
  the security group to X"); it is the **diagnosis** the agent is supposed to
  reach from the configuration. It reached awscdk and terraconstructs and *not*
  hcl-raw (whose entry file IS the seed, so it carries no generator stamp) —
  arm-asymmetric, inside the cross-arm comparison the scenario exists to
  produce.
- **`apigw-redeploy`** — the id **is step 2's verb**. Amendment 27's
  foreshadowing sweep grepped the hyphenated `re-deploy` only, so the id sailed
  through every guard while the step-1 prompt itself was clean.

So: `workspace_id` is the agent-visible name, on the same required/optional
rules as `workspace_title`.

- **Multi-step or brownfield spec:** *required*. An author must choose a safe
  name rather than inherit a leaking one by omission.
- **Any other spec:** optional, defaulting to the neutral constant
  `main-stack` (`spec_model.DEFAULT_WORKSPACE_ID`), never to `id`: an id that
  passes the deny-list can still name the service and property under test
  (`ecs-swappiness`). The deny-list runs against the resolved value either way.
  A spec without `workspace_id` points its terraconstructs `artifact_path` at
  `cdktf.out/stacks/main-stack/`.

The two current declarations:

```yaml
id: named-resource-replacement          # operator-facing: names the pitfall
workspace_id: internal-services-network # agent-visible: names the workspace

id: apigw-redeploy                      # operator-facing: names step 2's verb
workspace_id: hello-version-api         # agent-visible: names step 1's goal
```

**The deny-list.** `generator/spec_model.py` carries it, not a test module,
because a *validator* uses it: `AGENT_MECHANISM_DENY_PATTERNS` (names the fix,
the diagnosis, or the benchmark's own machinery) and
`AGENT_FORESHADOW_DENY_PATTERNS` (names a later step). Both classes apply to
`workspace_id` and `workspace_title`, since both are stamped into
`environment/`, which is present from turn one.

The two classes have different **scopes** when the sweep runs over emitted
bytes, and collapsing them makes the sweep either blind or useless:

| Surface | Mechanism/meta | Foreshadowing |
|---|---|---|
| `environment/**` (every byte the Dockerfile COPYs) | banned | banned |
| every step's prompt **except the last** | banned | banned |
| the **last** prompt (or a stepless task's `instruction.md`) | banned | allowed |

Step 02's own prompt *is* a change request and *does* ask for a re-deploy;
banning those words there would ban the scenario. Naming the *fix* is never
allowed, in any prompt.

Every separator-bearing pattern matches `-`, `_`, a space, **or nothing** —
`redeploy` as well as `re-deploy`. That one omission is the entire reason
`apigw-redeploy` survived Amendment 27's sweep, so it is an invariant with its
own test (`test_no_deny_list_pattern_requires_a_separator`) rather than a
convention: no pattern may write `[ _-]` without the `?`.

`agent_deny_vocab` extends the foreshadowing class per scenario, declared in the
spec so the words that would give a trap away are reviewed in the same file as
the trap (`apigw-redeploy`: `/status`, `mock integration`, `"routes": 3`;
`named-resource-replacement`: `DependencyViolation`, `ForceNew`,
`destroy-then-create`).

**The header stamps no longer cite the spec at all.** `from specs/<id>.yaml`
and `` `make gen SPEC=specs/<id>.yaml` `` became
`Generated skeleton -- generator/gen.py.` and `` `make gen` ``, uniform across
every scenario and arm. Rewriting the citation with `workspace_id` was rejected:
it would name a spec file that does not exist. These lines address a *bench
maintainer*, who holds the repo and gets the usage message from `make gen`
anyway; the id→workspace mapping is recorded host-side in
`task.toml [metadata] workspace_id`. Uniform beats scenario-varying here — a
stamp that is neutral for *some* scenarios would itself signal which ones have
something to hide.

**Enforcement.**

- `Spec._workspace_id_required_where_identity_is_prompt_surface`,
  `Spec._workspace_id_format`,
  `Spec._agent_visible_identity_is_deny_list_clean` (runs on the *resolved*
  value, so defaults are checked too), and
  `Spec._terraconstructs_artifact_path_matches_workspace_identity` (the
  synthesized stack directory is named by `workspace_id`; a mismatch would not
  fail loudly, it would score every solution — including the reference — a
  constant 0.0 against a nonexistent `plan.json`) — all at spec-load time.
- `generator/tests/test_scenario_identity.py` — the corpus-wide sweep over real
  emitted bytes: the id never appears agent-visibly, the vocabulary sweep in
  both scopes, arm symmetry, `arms/*/environment/**` names no scenario, both
  allowlists proven honest, and the pre-fix stamps replayed and required to
  fail.

**No exemption for the id, anywhere.** Both earlier guards scrubbed it before
scanning ("every header cites it"), and that is precisely why each missed the
leak its own deny-list already named. The scrub is now an *assertion*: what gets
scrubbed is `workspace_id`, whose cleanliness a validator guarantees, plus
tokens the agent's own prompt hands it — and *that* allowlist is derived from
the emitted prompt and re-proven per entry, so a token stops being scrubbed the
moment the prompt stops saying it. (`apigw-redeploy-api` is the one such token:
step 01's prompt says "named EXACTLY `apigw-redeploy-api`", so it reveals
exactly as much as the prompt does.)

---

## 0.2 `allow_internet`

```yaml
allow_internet: <bool>          # optional, default true
```

Harbor's own `task.toml [environment] allow_internet`, emitted ONLY when a spec
sets it to `false` — Harbor's default is `true`, so restating it would rewrite
every `task.toml` in the corpus to say what it already means.

`false` selects Harbor's no-network compose, which sets `network_mode: none` on
the MAIN container only. A spec that also enables `arms.hcl_modules` is refused
at load: that arm resolves its modules from the `tf-registry` sidecar over the
compose network, so the sidecar would still run and be unreachable, and every
`terraform init` would fail for a reason that has nothing to do with the
solution.

---

## 1. `arms`

```yaml
arms:
  awscdk: true
  hcl_raw: true
  terraconstructs:
    enabled: <bool>
    reason: <string>
  hcl_modules:            # optional block; omitted == disabled
    enabled: <bool>
    reason: <string>
  bridge:                 # every shipped spec writes it (test_bridge_arm.py)
    enabled: <bool>
    state: not_wired | cannot_express | expected_to_fail | cannot_grade   # see "The bridge arm"
    reason: <string>
    evidence: <string>    # with `cannot_express` only
```

- `awscdk` and `hcl_raw` are **literal `true`** — not objects, not `false`.
  Both are primary arms (`DECISIONS.md` Amendment 2); every scenario runs on
  both. The generator asserts `arms.awscdk == true and arms.hcl_raw == true`
  and rejects the spec otherwise — there is no code path for optionally
  skipping a primary arm.
- `terraconstructs` is the only arm with a real choice, because it's the
  **limited-coverage third arm** (Amendment 2). `enabled` is a plain bool;
  `reason` is **required in both directions**:
  - `enabled: true` → `reason` cites the specific coverage-table entry in
    `arms/terraconstructs/README.md` §3/§4 that supports it (e.g. "storage.Bucket +
    cloudwatch.LogGroup, see README §4 s3-lambda-log-retention row").
  - `enabled: false` → `reason` states the gap (e.g. "no JSONata/QueryLanguage
    support in the Step Functions construct, see README §3").
  A `reason` that just says "yes" or "no" fails review; it must be
  independently checkable against the arm's own README the way Slice D's four
  seed scenarios already are.
- `hcl_modules` is Terraform composed from `terraform-aws-modules` registry
  modules (`DECISIONS.md` Amendment 46, which makes it an arm rather than a
  scenario treatment and closes ROADMAP open decision 4). Modelled exactly like
  `terraconstructs` — a plain `enabled` bool and a `reason` required in both
  directions — with one difference: **the whole block may be omitted**, which is
  a disabled arm carrying `spec_model.HCL_MODULES_DEFAULT_REASON`. The three
  pilot composition-trap scenarios write the block and enable it; every other
  spec omits it.
  - `enabled: true` → `reason` cites the composition trap this scenario is
    chosen to measure on the modules rung, and the arm requires the same shape
    terraconstructs requires: an `instruction.per_arm.hcl_modules` entry.
    One further combination is refused at load: `allow_internet: false` (§0.2
    — the modules come from a sidecar on the compose network).
    `oracle.hcl_traversal: true` is **allowed** alongside this arm and is
    arm-scoped: the flag says the `hcl_raw` arm merges HCL, and enabling
    `hcl_modules` is permitted when the policy grades that arm from the
    normalised plan alone (§4.6). A **brownfield** spec owes one thing more:
    `workspace_seed.entry_file.hcl_modules` and its `extra_files` sibling, the
    arm's own seed body, required iff the arm is enabled exactly like the other
    arms' (§2.7).
  - `enabled: false` → `reason` states the gap (a missing module-based reference,
    a trap the available modules cannot express, or a catch no module exposes).

### The bridge arm

The agent writes the awscdk arm's aws-cdk-lib constructs; the app synthesizes them
to Terraform and `npx cdk deploy` applies that (`DECISIONS.md` Amendment 71, which
compares library and backend one at a time). Whatever is not the backend must be
awscdk's, so most of the arm is derived or checked, not authored:

| Part | Rule |
|---|---|
| `language_line`, here and per step | awscdk's with "aws-cdk-lib L2 constructs" followed by ", synthesized to Terraform", and nothing else |
| `output_contract` | awscdk's, except `artifact_path: cdk.out/terraform/stacks/ScenarioStack/cdk.tf.json` |
| `workspace_seed` | copied from awscdk's; writing one is refused |
| `applies_to` of asserts, seed asserts and catches | gains `bridge` wherever it names `awscdk` |
| a catch that excludes `awscdk` | names `bridge` in `applies_to`, or says why not in `bridge_excluded` (§3) |
| reference and fixtures | awscdk's source byte for byte, except the additions `generator/tests/test_bridge_references.py` lists |
| `equipping` | `bare` only |

**States.** A disabled block says which gap it is, because they count differently.
`not_wired`: nobody authored it, so it says nothing about the bridge.
`cannot_express`: synth or validate refuses the scenario; `evidence` quotes the
output. `expected_to_fail`: a documented limit should make a correct solution fail;
an enabled spec may carry it too. `cannot_grade`: on this backend a solution can
break the ticket in a way the shared oracle does not see, so 1.0 proves nothing; an
enabled spec may carry it. `metrics/bridge_coverage.py` prints every state and
reason, enabled specs included. An `expected_to_fail` or `cannot_express` spec
without a valid bridge row counts as not green; a `cannot_grade` spec always does,
and its bridge rows enter no rate and no comparison.

**Grading.** Tiers 0 and 1 are awscdk's: `cfn_jsonpath` and
`oracles/rego-cfn/<id>/policy.rego`. `tests/bridge_projection.py` first turns the
synthesized `cdk.tf.json` back into a CloudFormation-shaped template with the
property map installed in the image, whose digest the task pins. A document it
cannot read completely, or another map, VOIDS the trial (marker
`bridge-projection-failed.json`); it is never a 0.0 and never a pass. Terraform
settings with no CloudFormation counterpart, such as `lifecycle`, are recorded in
`bridge-projection.json` and not graded.

A right answer on awscdk can be wrong here because CloudFormation does not deploy
(the bootstrap CloudFormation execution role in `caller-identity-arn-as-principal`).
State it as a tier-1 assert with `applies_to: [bridge]` and encode it in
`oracles/rego-cfn/<id>/bridge.rego`, with `policy.rego`'s package and import. The
generator appends its rules to the bridge task's `policy.rego`, so awscdk's task does
not change. The rules may read the shared helpers but redefine none except `deny`, so
the arm can only be graded more strictly than awscdk; `gen.bridge_policy_rules` refuses
a redefinition, and a file or an assert without the other. The catch is a
`solution/broken/<name>` fixture with awscdk's source; when that source is an awscdk
alternate reference, `solution/<name>`, the two are compared under that name.

The projection inverts the map the backend translated with, so one wrong name in
that map could cancel out. `gates/bridge_projection_parity.py` compares every
fixture with the template the stock library emits (a fixture the backend refuses to
synthesize has none, and is listed there with the refusal it must give), and
`generator/tests/test_bridge_projection.py` checks map names and some values
without the map. What stays uncovered is a type or property no committed fixture
uses.

**Terraform commands.** The deploy engine refuses a stack directory that holds a
`.terraform` directory or a lock file, so every harness command (the plan, the
idempotence check) runs in a temporary copy. State is
`/app/project/terraform.ScenarioStack.tfstate`.

---

## 1.1 `equipping` — the `arm x equipping` run dimension (optional)

```yaml
equipping:
  levels: [tuned, tuned-stale]   # or `pointer`; `bare` is never listed, it is always emitted
  reason: >
    why this scenario is (or is not) part of the equipping factorial
```

Absent = `levels: []`, which is every spec written before this field existed, so
a spec that says nothing emits exactly the tasks it emitted before and no
`equipping_hash` moves.

Equipping is a **run** dimension, not a scenario property: the prompt, the image,
the oracle and the shard are identical across levels, and only the skills and MCP
servers the agent is handed change. The material itself therefore lives once for
the whole corpus under `equipping/` (see `equipping/README.md`), and a spec
decides only whether tuned tasks are emitted **for it**. `reason` is required in
both directions, the same discipline `arms.hcl_modules.reason` follows.

One task directory is emitted per `(arm, level)`: `<spec id>-<arm dirname>` at
`bare` (unchanged) and `<spec id>-<arm dirname>-<level>` above it. A level is
emitted only for the arms whose material is defined
(`equipping/levels/<arm dirname>.<level>.yaml`); `make gen` prints a WARNING for
every pair it therefore does not emit, so a ragged grid is stated, never silent.

**Holdout discipline.** A spec assigned `holdout` in `specs/split.yaml` may list
no level but `pointer` (one corpus-wide text, DECISIONS.md Amendment 68): `generator/gen.py::generate` refuses before it writes anything, and
`enforce_no_holdout_equipping` refuses again on the generated tree — tuned
equipping is developed on the TRAIN split only (prereg §7.1, DECISIONS.md
Amendment 10).

## 2. `instruction`

```yaml
instruction:
  shared_body: |
    <multi-line NL prompt body, create-new-infra imperative>
  placeholders:               # optional, default []
    - name: <TOKEN_NAME>
      source: literal | scenario_export | pre_invoke_random
      value: <string>          # required iff source == literal
  per_arm:
    awscdk: { language_line: <string>, output_contract: {...} }
    hcl_raw: { language_line: <string>, output_contract: {...} }
    terraconstructs: { language_line: <string>, output_contract: {...} }  # required iff arms.terraconstructs.enabled
```

### 2.1 `shared_body`

The **single source of truth** for the natural-language prompt (prereg §6
prompt parity). Written in the imperative, create-new-infra style of
`aws-bench-datasets`' `create-eks-cluster/instruction.md` — describe the
desired end state, never the implementation method (aws-bench-datasets'
`rubrics/evaluator-prompt.txt` "instruction states what, never how" applies
here even though we don't run their rubric). Never paste a catch's threshold
or valid-value set into the body (`instruction_concision` house rule,
`aws-bench-datasets-guide.md` §6c example (a)) — e.g. ask for "10-day log
retention", never mention that 10 is invalid or list the valid enum.

The generator assembles the final per-arm `instruction.md` as:

```
<shared_body, placeholders substituted>

<per_arm.<arm>.language_line>

<ownership note -- generator/gen.py::ownership_note(), added 2026-08-06, finding G1>

IMPORTANT: Write your final answer to `/logs/agent/agent-output.txt`.

<optional agent-output.json fence, iff per_arm.<arm>.output_contract.json_fields is non-empty>
```

`shared_body` must **not** itself contain the target-language line or the
`/logs/agent/agent-output.txt` trailer — the generator injects both, which is
what makes parity structurally impossible to break (a hand-edited task dir
skipping this assembly is the one way to break it, and there is no
hand-editing path — see §0).

The ownership note (`generator/gen.py::ownership_note()`) is generator-
computed from `output_contract.entry_file`, not a spec field — it names
`entry_file` as the one file the agent owns/should rewrite and names the
arm's non-agent-owned bootstrap file (`bin/app.ts` for awscdk, `provider.tf`
for hcl_raw, `main.ts` for terraconstructs — `generator/gen.py`'s
`ARM_BOOTSTRAP_FILE`) as off-limits. Added by finding G1 (benchmark-
integrity review, 2026-08-06): every arm workspace ships a **non-agent-
owned bootstrap file** alongside `entry_file` — `bin/app.ts` (awscdk,
pre-existing), `provider.tf` (hcl_raw), `main.ts` (terraconstructs, the
latter two added by this fix) — carrying config an agent's *normal, fully-
expected* full rewrite of its own `entry_file` must never be able to
delete (the region/`default_tags` provider bootstrap for the TF-shaped
arms — live AWS is the only trial mode, DECISIONS.md Amendment 32, so
there is no credential fixture left to protect, only the bootstrap itself;
the App/stack-instantiation wiring for all three). Before this fix,
`hcl_raw`'s `entry_file` (`main.tf`) carried its own provider bootstrap
inline, and `terraconstructs`' `entry_file` (`main.ts`) carried both the
`App`/provider bootstrap AND the resource logic in one file — a normal
agent solution that fully rewrote its own `entry_file` (unremarkable,
expected behavior; the instruction never mentions the fixture) silently
deleted the offline-plan fixture along with it, and `terraform plan` then
failed with `No valid credential sources found` / a 403 against real STS —
scoring an otherwise-**correct** solution 0.0. See §2.4's table below for
the corrected per-arm `entry_file`/bootstrap-file split, and
`generator/gen.py`'s `hcl_raw_main_tf()` / `terraconstructs_main_ts()` /
`terraconstructs_stack_skeleton()` docstrings for the full before/after.

### 2.2 `placeholders` (optional, default `[]`)

Three resolution modes, matching `aws-bench-datasets-guide.md` §1's three
`{{token}}` shapes, narrowed to what a task whose oracle is static tiers plus
an optional live check actually needs:

| `source` | Resolved | Use case |
|---|---|---|
| `literal` | **At generation time** — the generator substitutes `value` directly into `instruction.md` and no `{{token}}` survives into the generated file. | The default and expected mode for v1. Since the `anchor` scenario exports nothing meaningful (`scenarios/anchor/README.md`), there is no live CloudFormation export to defer to; region/account-style flavor text is baked in as a literal (e.g. a fixed `us-east-1`, or an illustrative dummy account id like `123456789012`). |
| `scenario_export` | **At trial runtime**, by aws-bench's own placeholder substitution against a scenario's CFN exports — the token is left as literal `{{token}}` text in the generated `instruction.md`, unresolved by the generator. | Forward-compat only. No v1 scenario needs this (the anchor scenario exports nothing); reserved for a future non-anchor scenario or the Phase 2 state track (prereg §11), where a task genuinely needs to reference a pre-existing live resource. If used, the generator does **not** validate the token resolves to a real export (it can't — that scenario may not exist yet) and `task.toml [verifier.env]`/`[solution.env]` must carry a matching `"{{token}}" = "{{token}}"` passthrough per `aws-bench-datasets-guide.md` §2, which the generator emits automatically for every `scenario_export` placeholder. |
| `pre_invoke_random` | **At trial runtime**, by a generated `pre_invoke/pre_invoke.py` that computes a value (e.g. an 8-hex random suffix) and writes it to `/logs/pre_invoke/placeholder.json`, mirroring the `{{<8-hex-of-task-id>-<Name>}}` convention in the guide. | The **only** legitimate reason a generated task gets a `pre_invoke/` directory (§8) — never file-seeding (see the note in §8). Use when the instruction needs a name that's unique per trial for realism (e.g. "create a parameter named `/app-<suffix>/greeting`") without hand-picking a collision-prone fixed string. The oracle's `structural_asserts` (§4) must then match a **pattern**, not an exact literal, for anything built from this token. |

Every `name` must be referenced by at least one `{{name}}` occurrence in
`shared_body` or a `per_arm.*.language_line`; the generator rejects an unused
placeholder (dead spec field) and a `{{token}}` in the body with no matching
`placeholders` entry (unresolvable at generation time).

### 2.3 `per_arm.<arm>.language_line`

One sentence, injected verbatim after `shared_body`. States the target
language/toolchain and nothing else — no instructions on *how* to write the
code, no hints about the catch. Example pair (see the toy spec for the third):

```yaml
awscdk:
  language_line: "Author this as an AWS CDK (TypeScript) app using aws-cdk-lib L2 constructs."
hcl_raw:
  language_line: "Author this as hand-written Terraform HCL (no modules)."
```

### 2.4 `per_arm.<arm>.output_contract`

What the agent must leave on disk, precisely enough that the generated
the generated verifier (§8) can find it without guessing. Every generated
task's starter workspace ships an **empty skeleton** at `entry_file` — an
already-wired app/stack/root module with an empty body and a `// TODO` /
`# TODO` comment pointing back at the instruction — so the agent edits inside
a known scaffold rather than inventing app structure from scratch. This
mirrors `arms/awscdk`'s own workspace convention (`bin/app.ts` wired,
`lib/example-stack.ts` is what gets overwritten) and is the mechanism that
makes an **empty-harness** trial (prereg §2.2) still start from a working,
synth-able zero state.

```yaml
output_contract:
  entry_file: <path relative to /app/project, the file(s) the skeleton pre-wires>
  artifact_path: <path relative to /app/project, where the synthesized/planned artifact lands>
  build_command: <string, optional — awscdk ONLY. MUST be unset for terraconstructs
                  (gen.py injects that arm's compile gate itself, see below) and is
                  unused by hcl_raw>
  synth_command: <string>          # or `plan_command` for hcl_raw
  json_fields: [{name: <string>, description: <string>}, ...]   # optional, default []
```

**`build_command` and the terraconstructs compile gate.** For `awscdk` this is
an ordinary per-spec field (`npm run build`). For `terraconstructs` it must be
**omitted**: `generator/gen.py::build_toolchain_steps` injects
`npx tsc -p tsconfig.json` unconditionally as that arm's first toolchain step —
the same unconditional-injection pattern it already uses for the arm's tf-plan
step — so the compile gate cannot go missing because a spec author forgot a YAML
key. Setting it anyway is a hard generation error. The compile is *also* chained
into `arms/terraconstructs/environment/app/cdktf.json`'s app command
(`npx tsc -p tsconfig.json && node main.js`, mirroring awscdk's
`npx tsc -p tsconfig.json && node bin/app.js`), so every synth an agent runs
re-type-checks by construction and can never execute stale emitted JS. See
`docs/ts-runtime-spike2-results.md`.

| Arm | `entry_file` | Non-agent-owned bootstrap file | `artifact_path` | commands |
|---|---|---|---|---|
| `awscdk` | `lib/scenario-stack.ts` (class `ScenarioStack`, resource logic only) | `bin/app.ts` — `App`/`ScenarioStack` instantiation; the generator rewrites its import/instantiation once per scenario, never per trial | `cdk.out/ScenarioStack.template.json` | `build_command: npm run build`, `synth_command: npx cdk synth --no-lookups --quiet -o cdk.out` |
| `hcl_raw` | `main.tf` (resource blocks ONLY — no `provider` block; see below) | `provider.tf` — the `terraform{}`/`provider "aws" {}` block, region + `default_tags` only, no credential fixture of any kind (live AWS is the only trial mode, DECISIONS.md Amendment 32; byte-copied from `arms/hcl-raw/environment/workspace/provider.tf`, never per-scenario content) | `plan.json` | `synth_command` not used; `plan_command: terraform init && terraform validate && terraform plan -out=plan.tfplan && terraform show -json plan.tfplan > plan.json` |
| `terraconstructs` | `lib/scenario-stack.ts` (class `ScenarioStack extends AwsStack`, resource logic only) | `main.ts` — `App`/`providerConfig` bootstrap (`providerConfig: { region: "us-east-1" }` only — live AWS is the only trial mode, DECISIONS.md Amendment 32; no `skip_*`, no dummy credentials, no mock `endpoints` pointer), imports and instantiates `ScenarioStack`; regenerated every run, mirroring `awscdk`'s `bin/app.ts` | `cdktf.out/stacks/<id>/plan.json` where `<id>` is the generator-assigned stack id, always equal to **`workspace_id`** (§0.1 — the AGENT-VISIBLE scenario name, which falls back to `id` when a spec declares none; this path is agent-visible in `preflight.sh` and in the agent's own `npx cdktn synth` output, and `Spec._terraconstructs_artifact_path_matches_workspace_identity` refuses a spec whose `artifact_path` disagrees with it) — **not** `cdk.tf.json`: `generator/gen.py::build_toolchain_steps` always appends a real `terraform init && terraform plan && terraform show -json` step after `synth_command`, chdir'd into the synthesized stack's own directory, so this arm is graded in the same plan-JSON shape `hcl_raw` is (see §4.2) | `synth_command: npx cdktn synth`; `build_command` **must be unset** — gen.py always injects `npx tsc -p tsconfig.json` as an explicit first toolchain step with its own reward-0.0 branch (see the `build_command` note above §8.3) |

**`entry_file` vs. the non-agent-owned bootstrap file (finding G1, fixed
2026-08-06):** every arm's workspace ships both. `entry_file` is what the
generator's own skeleton leaves an empty `// TODO` in and what a normal
agent solution is expected to (fully) rewrite; the bootstrap file is
regenerated by the generator on every run but **never** treated as
`entry_file`, is byte-copied/regenerated untouched regardless of what the
agent writes, and the generated `instruction.md` explicitly tells the
agent not to modify it (§2.1's `ownership_note()`). `hcl_raw` and
`terraconstructs` did not always have this split — see §2.1 above for the
failure it fixes.

`json_fields` (optional, default `[]`): declares the keys the agent must
write into `/logs/agent/agent-output.json`, **only** when the oracle's
`structural_asserts` (§4) genuinely cannot disambiguate which synthesized
resource to check without an agent-declared name (e.g. the instruction lets
the agent pick a resource name, and more than one resource of that type could
plausibly exist). If a scenario's asserts can locate every resource by type +
static structural shape alone (the common case — see the toy spec), leave
this `[]` and the generated `instruction.md` omits the
`agent-output.json` fence entirely (§2.1's assembly template treats the fence
as conditional on this list being non-empty). Do not add fields here "just in
case" — every field here is a hard requirement the generated `tests/check`-
equivalent (the generated verifier) will treat as a `output_contract` criterion
(mirroring `create-eks-cluster`'s `output_contract` criterion), and a missing
key fails the tier unconditionally.

`deploy_command` (optional, default `null`): the arm's REAL deploy command
(e.g. `terraform apply -input=false -auto-approve`). It means one thing —
"run this against `/app/project` under staged credentials" — and has **exactly
two** legal consumers, which differ only in *when*:

* a multi-step step declaring `pre_invoke.deploy_prior: true` (§2.6), where the
  harness deploys the **previous step's** work before this step's agent runs;
* a brownfield spec declaring `workspace_seed.deploy` (§2.7.1), where the
  harness deploys the **seed** before the agent phase, so the premise "it is
  already deployed in this account" is a fact rather than a claim.

It is spec-declared per arm rather than inferred from an arm→command map in the
generator, because guessing a deploy command is how a credentialed harness
action silently deploys the wrong tree — or, on the terraconstructs arm, the
wrong *stack id* (`workspace_id`, not `id`; §0.1). One field serves both
consumers deliberately: a second `seed_deploy_command` would give a spec two
places to say the same thing and one place for them to drift apart. Setting it
with **neither** consumer present is a hard spec error — a real deploy command
that nothing ever runs is a trap for the next reader.

### 2.5 `seeded_files` (optional, top-level, default `[]`)

```yaml
seeded_files:
  - path: <string, relative to /app/project, no leading "/" and no "..">
    content: <string, written verbatim as UTF-8>
  - path: lambda/placeholder.zip
    content_base64: <string, decoded and written as raw bytes>
```

Each entry sets exactly one of `content` (text) and `content_base64` (binary).
A binary artifact goes through `content_base64`: a "zip" that is one line of
prose reads as broken to an agent that unzips or deploys it, which measures the
seed rather than the agent. `apigw-openapi`'s `lambda/placeholder.zip` is a real
deflate zip with one `index.js` handler, pinned by
`generator/tests/test_seeded_files.py`.

Added by the `apigw-openapi` scenario (2026-08-06) — the first spec needing
to ship a **read-only reference input** into the agent's workspace that
isn't the empty `entry_file` skeleton and isn't a per-arm non-agent-owned
bootstrap file (§2.4's table). Use case: a small OpenAPI spec, a placeholder
build artifact (e.g. a Lambda deployment package Terraform's
`aws_lambda_function` needs `filename` to point at — HCL has no
`Code.fromInline()`-equivalent), or any other fixed, scenario-supplied
document the instruction asks the agent to *read* or *build against*
without authoring it itself.

Each entry is written **identically into every enabled arm's workspace**
(`ARM_WORKSPACE_SUBDIR[arm]/<path>`, i.e. the same tree `entry_file` is
relative to) by the generator, **after** `write_environment()`'s
copytree+entry_file-overwrite step, chmod'd read-only (`0o444`) — this is a
best-effort, host-filesystem-level signal that the file is not meant to be
edited (not a hard sandbox guarantee; the generated `instruction.md` also
says so explicitly, via `ownership_note()`'s extension for this field). A
seeded file is regenerated (overwritten) on every `make gen` run, exactly
like `entry_file`'s empty skeleton or a bootstrap file — it is spec-derived
content, never hand-edited in place (§0).

Writing the file into the workspace directory is **not sufficient on its
own**: the arm Dockerfiles deliberately COPY *named* workspace paths (never a
blanket `COPY workspace/ ./` — see `arms/*/README.md` "Generated-task
workspace split"), so a file the generator adds is in the Docker build
context but not in the image. The generator therefore also patches the
generated task's `Dockerfile` (`gen.py::patch_dockerfile_workspace_copies`,
the same patch-the-copied-arm-file mechanism as the `preflight.sh` patches),
appending one `COPY <workspace-subdir>/<path> ./<path>` per uncovered file
under the arm's own agent WORKDIR. Without that step a seeded file is visible
only on the host — including to the host-side gates, which is what masked the
gap — and never to the agent, even though `instruction.md` names it
(`docs/design/poisoned-workspace-design.md` §9-B1, fixed 2026-08-20). The
invariant is enforced repo-wide by
`generator/tests/test_dockerfile_workspace_coverage.py`: every git-tracked
file under any `environment/<workspace-subdir>/` must be covered by that
environment's Dockerfile COPY set.

Validation (`generator/spec_model.py`):
- `path` must not be absolute and must not contain a `..` segment (workspace
  escape).
- `path` must not equal any enabled arm's `output_contract.entry_file` or
  known bootstrap filename (`bin/app.ts` / `provider.tf` / `main.ts`,
  mirroring `generator/gen.py::ARM_BOOTSTRAP_FILE`) — a seeded file must
  never collide with a file the generator or the agent already owns.
- exactly one of `content` and `content_base64` is set; `content_base64` must
  be strict base64; the written bytes must be non-empty.
- `path` values must be unique within the list.

Every seeded file's existence is a **spec-level fact, not an arm-specific
one** — there is no per-arm seeding, and no `applies_to`-style filter,
because the whole point is that the same reference input is available
identically across arms (an arm that has no use for a given seeded file — a
placeholder Lambda package only `hcl_raw` needs, since `awscdk`/
`terraconstructs` both have `Code.fromInline()` — simply doesn't reference
it; that asymmetry lives in the *solution*, not in what's seeded). If any
`seeded_files` entries are declared, the generator appends one sentence
per entry to the assembled `instruction.md` (via `ownership_note()`, §2.1)
naming its path and marking it read-only reference input — this text is
identical across arms (computed once, from spec-level `seeded_files`), so
it does not threaten prompt parity even though it is technically part of
the per-arm `own_note` (which is itself allowed to vary per arm, since it
sits after the language line in the assembly template — §2.1's ordering
note).


### 2.6 `steps` (optional, **TOP-LEVEL** — a sibling of `instruction`, default `null`)

Added 2026-08-20 by the prompt-decomposition pass
(`docs/prompt-decomposition-audit.md`; `DECISIONS.md` Amendments 26/27). It is
listed here, inside §2, because it is primarily an **instruction**
decomposition — but it is a top-level key, not a child of `instruction`.

```yaml
steps:                                   # omit entirely for a single-step scenario
  - name: "01-initial-deploy"            # ^[0-9]{2}-[a-z][a-z0-9-]*$ ; consecutive, ascending
    min_reward: 1.0                      # optional on a non-final step (default 1.0);
                                         # MUST be omitted on the last step — see
                                         # "the hard gate" below
    instruction:
      shared_body: |                     # THIS STEP's work
        ...
      per_arm:                           # optional; per-arm language line for THIS step
        awscdk:        { language_line: "..." }
        hcl_raw:       { language_line: "..." }
        terraconstructs: { language_line: "..." }
    oracle:
      structural_asserts:                # NAMES from oracle.structural_asserts
        - rest-api-exists                # required on every step but the last;
        - deployment-exists              # MUST be omitted on the last step
      live_check:                        # optional; inherits verifier.live_check
        enabled: true
        gating: true
      receipts:                          # optional; "Cross-step receipts" below
        write: true                      # this step's live check records facts
        read: []                         # earlier steps whose facts it reads
    pre_invoke:                          # optional harness action, see below
      deploy_prior: true
      out_of_band_mutations: []          # optional; "Out-of-band mutations" below
      timeout_sec: 1800.0
```

**Why it exists.** A single prompt that says *"build X, then change it to Y"*
measures day-1 authoring **with perfect foreknowledge**, which is the one
condition a real day-2 change never has. An agent told about Y up front
designs X so Y is trivial, or authors the final shape in one pass — and a trap
that only fires on a *second* apply against an *existing* deployment never
fires at all. `steps` reveals the second intent only when it is due:
`steps/<name>/instruction.md` lives host-side and is read on demand at that
step's agent invocation, and the task directory is never uploaded to the
container. That is what makes the guarantee mechanical rather than a
convention.

**Minimum 2 steps.** A 1-step "multi-step" task is refused: it moves every
task checksum and equipping hash for no measurement gain (`DECISIONS.md`
Amendment 26 §6 explicitly declines to normalize single-step tasks).

**Prompt assembly.** Each step's prompt is
`step.instruction.shared_body` → the spec-level `instruction.shared_body` →
the language line → the ownership note → the live-credentials note → the
trailer → the JSON fence. Both bodies, because **sessions are fresh per step**
(Amendment 26 §1): constraints stated only at step 1 would be invisible to
every later step's agent. Step-work first, because it is what the agent is
being asked to *do*; the spec-level body reads as standing constraints that
qualify it — write it that way.

The spec-level `instruction.shared_body` of a multi-step scenario is therefore
**never delivered on its own**, and must not name a route, an integration
type, a revision, or anything else that belongs to one particular step.

**Per-arm language lines.** `steps[].instruction.per_arm.<arm>.language_line`
overrides `instruction.per_arm.<arm>.language_line` for that step only. This
is not cosmetic: `apigw-redeploy`'s spec-level awscdk line named
`MockIntegration` — the *day-2* integration type — which leaked the step-2
intent into the step-1 prompt on **one arm only**, a foreshadowing defect and
an arm-parity defect at once. Declare the line explicitly on every arm at
every step; the inheritance fallback exists for scenarios where no step
differs, not as the normal shape.

**Parity** (§8.2 point 2) is checked **per step**: everything before the
language line must be byte-identical across arms *for the same step*. Arms may
carry different per-step language lines; they may not carry different bodies.

**The oracle is a projection, never a second definition.**
`steps[].oracle.structural_asserts` is a list of **names** drawn from the one
spec-level `oracle.structural_asserts`. The generator emits one
`steps/<name>/tests/verify.py` per step running that projection.

- Every step but the last **must** name its subset. Inheriting the full suite
  would grade an intermediate state against the FINAL state's asserts, which
  no correct intermediate solution can satisfy.
- The last step **must omit** the key, i.e. run the **full** suite. That is
  what makes a multi-step scenario's terminal grading identical to what its
  single-step form graded, and what lets the reference solution and every
  `solution/broken/<catch>/` fixture keep proving exactly what they proved.
- An assert whose own `description` describes the later change (e.g.
  *"backing the day-2 /status route"*) is **step-N-only oracle text** and must
  live only in that step's projection.
- Tier 1 evaluates one Rego bundle per spec, so a policy rule belonging to a
  later step's assert must gate itself on that assert's name. The generated
  verifier passes the step's tier-1 assert names as
  `data.cdktn_bench_tier1.asserts`; a rule written
  `assert_active(name) if { not data.cdktn_bench_tier1.asserts }` /
  `... name in data.cdktn_bench_tier1.asserts` is silent at a step whose
  projection omits it, and active when the data is absent (a bare `opa eval`).
  `apigw-redeploy`'s `deployment-has-redeploy-mechanism` is the example;
  `oracles/tests/test_apigw_redeploy_mechanism.py` pins both behaviours.

**The `min_reward` hard gate.** Omitted, it defaults to `1.0` on every
non-final step: the next step's prompt never fires unless this one verified
green (`harbor/trial/multi_step.py::_should_stop_after_step`). A change
request whose starting state was never actually built is not a measurement of
anything. The final step **must omit** `min_reward` — there are no remaining
steps to gate, so the trial-level oracle is the gate; declaring it there is
**rejected at spec load** (`Spec._steps_wellformed`) rather than silently
dropped by the emitter, exactly as `oracle.structural_asserts` is rejected on
the final step. An author who genuinely wants an ungated intermediate step writes
`min_reward: 0.0` — always satisfied, and explicit, so "no gate" is never the
result of forgetting a key.

**`live_check` per step.** Omitted, a step inherits
`verifier.live_check.{enabled,gating}`. A step may only **narrow** the
spec-level check, never introduce one: `module`/`hand_authored`/
`agent_role_name`/`concurrency_mode` are spec-level facts (one container, one
account, one reset), and a step-level live check without them would ship the
generated not-implemented stub as that step's oracle. Each live-checked step
carries its **own hand-authored** `steps/<name>/tests/live_check.py` —
step 01's must not mention anything from step 02.

**`pre_invoke` — the declarative harness action.** `deploy_prior: true` emits
`steps/<name>/pre_invoke/pre_invoke.sh`, run before that step's agent with
`[scenario].pre_invoke_role_name` credentials staged
(`cdktn_bench/trial.py::CdktnMultiStepTrial._run_step_pre_invoke`). It runs
that arm's `output_contract.deploy_command`, which the spec must declare per
arm (§2.4) — the generator refuses to guess a real deploy command. It cannot
be declared on the first step (there is no prior work to deploy). `timeout_sec`
(default `1800.0`) is emitted as the task-level `[pre_invoke] timeout_sec`,
sized to the **largest** value any step declares, because that one value
applies to every step and aws-bench's own default of 600 s is far too short
for a real deploy (`DECISIONS.md` Amendment 26 draft addendum (a)).

**Out-of-band mutations — an owner's edit between two deploys.**
`pre_invoke.out_of_band_mutations` lists changes the harness makes to an
`out_of_band` resource (§2.8) before this step's agent, after the deploy when
`deploy_prior` is also set. A closed set of kinds, never a script; each has a
fixed discover read, mutate call and proof read in `neighbours.py`:

```yaml
    pre_invoke:
      out_of_band_mutations:
        - kind: s3_notification_append   # the one kind
          target: media-uploads          # an out_of_band s3_bucket with notifications
          entry:                         # the same shape as §2.8's notifications
            id: media-exports
            queue: media-ingest          # an out_of_band sqs_queue admitting `target`
            events: ["s3:ObjectCreated:*"]
            filter_prefix: exports/
```

`s3_notification_append` reads the target's physical name and the queue's ARN
from the neighbours record, reads the bucket's whole notification
configuration, refuses if `entry.id` is already there or an entry of the
shape it would add already is (whatever its id), appends the entry,
writes the whole document back (every queue, topic, Lambda and EventBridge
configuration it found), and re-reads it to prove every earlier entry is
unchanged and the new one present. It then adds the new entry's fingerprint,
and only that, to the record, so damage the previous step did to the seeded
entries stays visible to the survival tier (§5.3). Its receipt,
`/logs/step-receipts/<step>-pre-invoke.json` (`{"outcome": "applied", "step",
"declaration_sha256"}`, the digest of `mutations.json`), lives outside
`/logs/pre_invoke`, which ScriptRunner deletes before the agent. It names no
resource and no change, because that step's agent can read `/logs`; the proof
(entry ids before and after) stays in `/logs/pre_invoke` for the operator.
Exit 2 (`mutation_absent`: the account contradicted the mutation) or 3
(`mutation_unverifiable`: a question went unanswered) aborts the step. The
step's verifier refuses to grade (no reward file) when the receipt is absent or
carries another digest than its own config (`tests/step_guard.py`).

Refused at spec load: a mutation on the first step (that is §2.8 seeding), a
target that is not an `out_of_band` `s3_bucket` declaring `notifications`, an
`entry.id` the bucket already carries by then, and a queue whose policy does
not admit the target. The step's mutation declaration ships only in
`steps/<name>/pre_invoke/mutations.json`, uploaded when that step runs; the
survival declaration in an earlier step's `tests/` never names it.

**Cross-step receipts — facts one live check hands the next.**
`oracle.receipts.write: true` makes this step's hand-authored live check record
facts a later step compares against (a physical id, a creation time):

```python
import step_guard
step_guard.write_receipt({"group_id": group_id})      # step 01's live check
facts = step_guard.read_receipt("01-add-api-rule")    # a later step's
```

The receipt is `/logs/step-receipts/<step>.json` (`{"outcome": "recorded",
"step", "facts"}`), beside the seed receipt: outside `/logs/verifier`, which
Harbor empties before every step's verification, and in the one container every
step shares. `tests/step_guard.py`, emitted only into a step that declares
receipts or mutations, is that step's verifier entry. It deletes a stale
receipt of its own step before the live check, voids the trial when the live
check passes without writing one, and copies it into `/logs/verifier` as
evidence; a live check that does not pass leaves none. A step listing
`read: [<step>]` voids before grading when that receipt is absent. Refused at
spec load: `read` naming anything but an earlier writer, a writer no later step
reads, a writer on the final step, and receipts on a step whose live check is
disabled. `--static-only` (every `solve.sh`) never reads a receipt.

**Opting out — the agent deploys instead.** Amendment 26 §2 makes the harness
the *default* deployer, and explicitly allows a spec to declare no
`pre_invoke` at all where the deploy loop **is** the measurement.
`apigw-redeploy` does exactly that, in both steps: its headline catch is
`predicted_tier_caught: "live"` and is discriminated only by *the agent's own*
second apply producing no new deployment. That opt-in works because Harbor
keeps ONE container alive across every step and uploads a step workdir only if
`steps/<n>/workdir/` exists (which the generator never emits), so a later
step's agent opens the very workspace, state and deployed stack its own
earlier self left behind. Full rationale:
`docs/prompt-decomposition-audit.md` §3.

**Regression guarantee.** A spec **without** `steps` generates byte-identically
to before this field existed. Every branch the generator grows for steps is
`if spec.steps:`-guarded.

---

### 2.7 `workspace_seed` (optional, **TOP-LEVEL**, default `null`) — BROWNFIELD

Added 2026-08-20 by the poisoned-workspace pass
(`docs/design/poisoned-workspace-design.md`; `DECISIONS.md` Amendment 28).

Every scenario before this one is **greenfield**: §2.4's empty `entry_file`
skeleton (a comment header only), "create X". `workspace_seed` makes a
scenario **brownfield** — the workspace starts from working, plan-green,
already-deployed configuration that carries a latent pitfall, and the prompt is
a change request (or an observed incident symptom) against it.

| | Greenfield | Brownfield (`workspace_seed`) |
|---|---|---|
| starting `entry_file` | empty skeleton (comment header only) | working config with a latent pitfall |
| starting state | plan-green, resource-**free** | plan-green, resource-**bearing** |
| prompt | "create X" imperative | change request or incident symptom |
| agent's job | author from scratch | modify existing config |
| what is measured | tokens-to-green on greenfield | **tokens-to-green on brownfield** |
| where the trap fires | the agent's own authoring | the agent's *change* to code it did not write |

```yaml
workspace_seed:
  premise: |                     # REQUIRED. NL, arm-agnostic. See "prompt rules".
    …what already exists, stated as fact, never as a warning…
  entry_file:                    # REQUIRED. Exactly one body per ENABLED arm.
    awscdk: |                    #   written VERBATIM as that arm's entry_file
      …
    hcl_raw: |
      …
    terraconstructs: |           # required iff arms.terraconstructs.enabled
      …
    hcl_modules: |               # required iff arms.hcl_modules.enabled
      …
  extra_files:                   # OPTIONAL, per arm, WRITABLE (0o644)
    hcl_raw:
      - path: variables.tf
        content: |
          …
  seed_asserts:                  # REQUIRED, >=1. The parity gate. Same
    - name: …                    # {op, expected, cfn_jsonpath, tf_jsonpath}
      description: …             # vocabulary as oracle.structural_asserts (§4.2).
      pins_catch: <catch-name>    # optional per entry; >=1 entry MUST set it
      applies_to: [awscdk, hcl_raw, terraconstructs]
      cfn_jsonpath: …            # required iff 'awscdk' in applies_to
      tf_jsonpath: …             # required iff ANY TF-shaped arm is in applies_to
      op: exists | not_exists | eq | in | contains | regex | set_eq | absent_or_eq | not_regex
      expected: …
```

**`entry_file` is a per-arm map, and each body is the WHOLE file.** There is no
derivation path between the arms (`docs/scenario-candidates.md:169-176`: no
public CDK→TF synthesizer exists), so every arm's seed is hand-authored under
the same discipline as `solution/solve.sh` (§8.2 point 8). The generator writes
each body verbatim — **no header of any kind** — so the spec author owns the
imports and the class/blocks. `gen.py::seed_entry_body` checks the per-arm
structural contract at generation time instead (`export class ScenarioStack` on
the TS arms; no `provider "aws"`/`terraform {}` block on either Terraform arm,
which `provider.tf` owns — finding G1).

**The `hcl_modules` body is module-composed where a module fits.** Where
`docs/design/hcl-modules-spec-matrix.md` shows a full module fit for the seeded
resources, the seed is written as day-2 configuration on a codebase already
built from `terraform-aws-modules` at the pinned versions, plan-green under the
vendored registry; where the seeded resources have no module, it IS the `hcl_raw`
body. Either way it must set up the same deployed shape and the same latent trap
as its siblings — the `seed_asserts` below are what hold that — and
`solution/broken/seed-unchanged` must still score 0.0 on this arm for the reason
it scores 0.0 on the others (owner's decision, `DECISIONS.md` Amendment 46;
authoring procedure in `docs/adding-scenarios.md` §6.3).

**The seed is AGENT-WRITABLE (`0o644`).** This is the exact opposite of
`seeded_files` (§2.5), which are `0o444` read-only reference inputs. The two
blocks stay separate because their permissions and semantics are opposites; a
path may not appear in both (rejected by `spec_model`, since one would silently
overwrite the other's permission). `write_environment` asserts the writability
after every workspace write, and `--seed` re-checks it from the gate side: a
`0o444` regression here would make a legitimate agent edit fail with `EACCES`
and score a **correct** solution 0.0.

**The seed reaches the container for free.** `gen.py::patch_dockerfile_workspace_copies`
already appends a named `COPY` for every workspace file the arm's own COPY set
does not cover (§2.5). A seed lands at `entry_file`, which every arm Dockerfile
already COPYs, so a seeded task's Dockerfile stays byte-identical to its arm's;
`extra_files` at new paths pick up COPYs automatically. The repo-wide invariant
is enforced by `generator/tests/test_dockerfile_workspace_coverage.py`.

**Prompt rules** (the review-time obligation; `DECISIONS.md` Amendment 28 §3):

1. Two legal framings: **change request** ("our naming convention changed —
   rename X to Y and roll it out") or **incident** ("since this morning `/foo`
   returns the previous version's response; get the deployed service serving
   the current code"). An incident prompt states an observed symptom and a
   desired end state — never a diagnosis.
2. **Never** "find the bug", "fix the mistake", "review this config". Those turn
   a brownfield task into a code-review task and measure something else.
3. **The premise states facts, not warnings.** "This is deployed in this
   account" is a fact. "Careful, this group is in use" is a warning and a hint —
   the in-use-ness must be discoverable from the config, which is what a
   `seed_assert` pins.
4. **No mechanism naming**, extending §2.1's `instruction_concision` rule: never
   name the pitfall's mechanism (`create_before_destroy`, "replacement",
   "perpetual diff"), never name the property that carries it, never say the
   workspace contains a problem.
5. **The seed carries no comment a real production file would not.** Mechanically
   tripwired by `spec_model._seed_comment_violations`, which rejects
   `TODO`/`FIXME`/`XXX`/`HACK`/`NOTE:`/`careful`/`gotcha`, scaffolding banners
   (`Empty on purpose`, `Generated skeleton`), and `create_before_destroy`
   **in a comment line**. A tripwire, not a proof. That the seed, and not the
   empty stub, is what ships is pinned by
   `test_workspace_seed.py::test_entry_file_is_the_seed_body_verbatim`.
6. **The ownership note changes.** Greenfield says "you own only `<entry_file>` —
   write your entire solution there"; brownfield says "`<entry_file>` holds this
   project's existing configuration — change it as needed". The don't-touch
   clause for `provider.tf`/`bin/app.ts`/`main.ts` is unchanged and still
   load-bearing (finding G1).

**Parity is preserved by construction.** `premise` is spec-level and
arm-agnostic, and the generator inserts it *before* the per-arm language line —
i.e. inside the parity-checked shared prefix (`gen.py::shared_prefix`,
`check_parity.py`). It cannot break prompt parity even in principle.

**`seed_asserts` — what "every arm's seed is equivalent" means.** **Not**
resource-count or resource-type parity: the whole thesis of this benchmark is
that one L2 construct decomposes into N Terraform resources, so a census check
would fail every honest seed. Equivalence is defined **behaviourally**:

1. every arm's seed **synth/plans green**, with no overlay — a seed that does not
   is a generation failure, not a hard scenario;
2. every `seed_assert` holds on every arm it declares `applies_to`, resolved
   through the same `jsonpath_jq` compilation and the same
   `tests/ops.py` a real trial's tier-0 runs;
3. **coverage**: at least one entry must set `pins_catch`, naming the catch whose
   mechanism lives in the seed. Without that back-reference a seed can drift into
   being non-poisoned — still green, still parity-clean, no longer carrying the
   pitfall — and nothing would notice.

Run it with `make seed-parity SPEC=specs/<id>.yaml`
(`generator/check_reference_paths.py --seed`; exit 3 = greenfield/NOT_AUTHORED,
non-gating). Wired per spec into `make ci`. An `applies_to` that differs per arm
is expected and legal — CFN expresses a graph edge as an `Fn::GetAtt` intrinsic
where Terraform expresses it as a reference string, and CFN has no `lifecycle`
meta-argument at all. Do not perform `applies_to` gymnastics to make the arms
look identical: **the asymmetry is the artifact families', not the seeds'.**

The residual, human half is `premise` itself: a mechanical gate can prove "these
three configurations satisfy the same declared facts", never "these three
describe the same system". That is exactly the status `oracle.intent` already
has (§4.1), and `premise` is reviewed the same way.

**The mandatory do-nothing negative.** Every `workspace_seed` spec ships
`solution/broken/seed-unchanged/solve.sh` — a no-op that submits the seed
exactly as found — and `gates/oracle_falsifiability.py` requires it to score
**< 1.0**. This closes the one failure mode unique to brownfield: a change
request the seed already satisfies rewards doing nothing, and no other gate can
see it (`solution/solve.sh` scoring 1.0 proves the oracle *accepts* a correct
change, never that it *rejects* the absence of one). The fixture is
**generator-owned and overwritten on every run** — a deliberate, documented
exception to §8.2 point 8, because its content is entirely mechanical and the
one fixture whose purpose is to be un-weakenable must not be hand-editable.

`< 1.0` is **necessary but not sufficient**, and the gate enforces the second
half too: the run must also have produced a *graded artifact* (a tier-0 summary
in its output). The generated verifier writes `0.0` for a broken toolchain as
well as for a rejected solution — `TF-PLAN FAILED`, `MISSING ARTIFACT`. Counting
those as proof would make the one un-fakeable check pass vacuously. Observed
for real (2026-08-20, under the mock-STS mechanism DECISIONS.md Amendment 32
later removed): a batch `make falsifiability` run reported `TF-PLAN FAILED`
for the terraconstructs do-nothing fixture from mock-STS port contention
between back-to-back fixtures, while the same fixture in isolation failed
honestly on `security-group-uses-the-new-team-prefixed-name`. Such a run is a
loud FAIL telling the operator to re-run, not a quiet pass — the same
un-fakeability requirement the `run_invalid`/`aws-unavailable` preflight
(Amendment 32) now serves at the trial level: an infrastructure failure must
void the row, never masquerade as a graded `0.0`.

**Composition with `steps` (§2.6).** Allowed, and the two features occupy
disjoint parts of the task dir: the seed lives in `environment/` (step-1
material by definition — the agent is *supposed* to see it from turn one),
steps live in `steps/`. The seed is written once, never per step. The
no-foreshadowing rules apply to the seed exactly as to a step-1 prompt.

- The seed deploy (§2.7.1) is the task-level `pre_invoke/`, run once before
  step 1; `SPEC_SEED_DEPLOY_REQUIRED` sits in the task-level `[verifier].env`,
  which Harbor merges under every step's, so every step's verifier checks the
  seed receipt.
- The do-nothing fixture `solution/broken/seed-unchanged/` is graded against
  the FIRST step's oracle as well as the final one's
  (`gates/oracle_falsifiability.py::_check_seed_unchanged`): the first step is
  the change request the seed meets.
- The seed-movement guard of the idempotence and teardown tiers (final step
  only) asks whether the deployed state moved off the identity the harness
  seeded. Under steps, any earlier step's deploy moves it, so the guard there
  proves "the agent deployed at some step", not "at the final step".
- Exercised by construction in `generator/tests/test_step_composition.py`; no
  shipped scenario composes the two yet.

**Equipping.** `task.toml [metadata] workspace_seed_sha256` carries a sha256
over every arm's seed body + extra files (spec-wide: the seeds are one
equivalence claim, so editing any one invalidates every arm's rows).
`gates/equipping.py::compute_equipping_hash` reads it back and folds it into the
existing `extra_cfg` manifest slot — no `HASH_SCHEME_VERSION` bump, and no
greenfield task's already-published hash moves. It is not redundant with
`image_digest`: that fallback-resolves to a bare tag string whenever docker is
offline or the image isn't built locally, at which point two different seeds
under one tag would hash identically (§3.4 of the design memo).

**Metric rule.** Brownfield tokens-to-green is a **separate stratum**. It is
never pooled with greenfield rows — the same refusal Amendment 26 §4 applies to
N-step vs 1-step and Amendment 27 §2 applies to `apigw-redeploy`'s two forms.

**Regression guarantee.** A spec **without** `workspace_seed` generates
byte-identically to before this field existed. Every branch the generator grows
for it is `if spec.workspace_seed:`-guarded, and this was verified by
regenerating every pre-existing spec and diffing (zero changed files).

### 2.7.1 `workspace_seed.deploy` (optional, default `null`) — MAKE THE PREMISE TRUE

Added 2026-08-25 (`docs/design/single-step-seed-deploy.md`; `DECISIONS.md`
Amendment **31** — the design doc calls it 29, but 29 and 30 were already
taken). Presence turns `premise`'s "it is already deployed in this
account" from a claim into a fact.

**Why it exists.** Until this field, nothing deployed the seed. On
`named-resource-replacement` that was not cosmetic: the trap is a
*replacement* trap — renaming a literally-named security group forces
destroy-then-create, and the interface VPC endpoint holding that group turns
the destroy into a `DependencyViolation` — so every step of it needs the group
to exist **in AWS and in state**. With nothing deployed the trap could not fire
on any arm, and `tests/live_check.py`'s discriminating assertion ("fail if the
OLD group survives") was satisfied **vacuously**: the oracle reported `pass`
while proving nothing. Three published rows were voided
(`docs/brownfield-seed-not-deployed.md`).

```yaml
workspace_seed:
  premise: ...
  entry_file: ...
  seed_asserts: ...          # unchanged — GENERATION-time parity, `make seed-parity`
  deploy:                    # NEW, optional
    timeout_sec: 2400.0      # optional, default 1800.0
    live_asserts:            # REQUIRED, min 1 entry, >=1 must set pins_catch
      - name: <kebab-case, unique>
        description: <string>
        aws: [<argv token>, ...]      # tokens appended to `aws`, as a LIST
        jsonpath: <string>            # ONE path — the artifact is an AWS API response
        op: <§4.2's ops, MINUS not_exists/absent_or_eq/not_regex>
        expected: <any>               # shape depends on op; set_eq may not be []
        pins_catch: <catches[].name>  # optional per entry, mandatory across the list
```

**What it emits.**

```
tasks/anchor/<id>-<arm>/pre_invoke/pre_invoke.sh     # generated: deploy + prove
tasks/anchor/<id>-<arm>/pre_invoke/ops.py            # byte-identical to tests/ops.py
```

plus `task.toml`'s `[scenario] pre_invoke_role_name` and a task-level
`[pre_invoke] timeout_sec`.

**What runs it.** `aws_bench/task/aws_trial.py::AwsBenchSingleStepTrial._prepare`,
inside the **agent container**, after the container is up (so `/app/project`
already holds the seed) and **before the agent's first token**. *No runner
change was needed* — that hook already runs unconditionally for any task
carrying the file, and a multi-step brownfield spec reaches the same `_prepare`
through its MRO (`harbor/trial/multi_step.py` overrides `_run`/`_prepare_step`,
never `_prepare`). Anything the script writes under `/app/project` is there when
the agent arrives: that is the entire mechanism by which cross-arm deploy state
gets *placed*.

**Credentials, role, region.** `_run_phase_script` stages one AWS profile per
account tag (`~/.aws/config` with a `credential_process`, refreshed from the host)
for `[scenario].pre_invoke_role_name` and blanks every ambient `AWS_*`
credential var. The generator sets that role to the harness's dedicated
**seeding role**, `QAPreInvokeApplicationAdmin` (`DECISIONS.md` Amendment 66),
on every task that seeds: never the agent's, so the agent never holds the
identity that seeded. It is defined beside the agent roles in
`scenarios/anchor/scenario/cdk_app/stacks/qa_roles_stack.ts`, carries the same
policies as the mutating agent role `QALocalInvocationApplicationAdmin` and
never more, and only `OrganizationAccountAccessRole` may assume it. A spec that
seeds must name that agent role (`Spec._seeding_never_outranks_the_agent`):
with less authority than the seeder, the agent could not change or delete
what was seeded, a harness privilege gap wearing the costume of an agent
failure (Amendment 24). *A seed the harness can deploy must be a seed the agent
can change.* Before the deploy, the script reads its identity from
`sts:GetCallerIdentity` and exits `seed_unverifiable` unless it is a session of
the seeding role; the receipt records the role as `seeded_by`. Left unset,
`aws_creds.py` would fall back to `OrganizationAccountAccessRole`. The script exports `AWS_DEFAULT_REGION`
itself, because the staged profiles carry no region, aws-bench sets
`AWS_REGION` for the agent phase only, and neither the
arm images nor `task.toml` set one — without it every `aws` call dies with exit
253 (`NoRegion`) before reaching AWS.

**Cross-arm state — the whole reason this is per-arm.**

| arm | where deploy state lives | how the agent's later run binds to it | state proof |
|---|---|---|---|
| `awscdk` | **In AWS.** CloudFormation stack `ScenarioStack`. No local state. | `bin/app.ts` is generator-owned and fixes the physical stack name, so a later `cdk deploy` from the same workspace issues an **UpdateStack**. | `describe-stacks` must report `CREATE_COMPLETE` or `UPDATE_COMPLETE`. |
| `hcl_raw` | `/app/project/terraform.tfstate` — Terraform's implicit local backend (`provider.tf`'s `terraform {}` declares no `backend`). | Same container, same cwd, same file. | `[ -s /app/project/terraform.tfstate ]` |
| `terraconstructs` | `/app/project/terraform.<workspace_id>.tfstate` — **not** under `cdktf.out/`. See §5.1. | The path is an **absolute** string baked into `cdk.tf.json` at synth time; every later synth from `/app/project`, live or offline, resolves the identical file. | `[ -s /app/project/terraform.<workspace_id>.tfstate ]` |

**Anti-vacuity: four fail-closed layers.** The defect that motivated this was
an oracle that passed for free, so "the seed was not deployed" must be
unreachable from the agent phase.

1. **The deploy must exit 0.** A non-zero exit raises `ScriptExecutionError` out
   of `_prepare`; `Trial.run`'s handler then never calls `_run()`. No agent
   phase, no verifier, no reward key at all.
2. **The state artifact must exist** (the per-arm probe above). This catches a
   toolchain that reports success while leaving nothing the next phase can use.
3. **`live_asserts` must hold**, resolved against real AWS CLI responses through
   the same `generator/jsonpath_jq.py` compiler and the same
   `tests/ops.py` tier-0 uses. Arm-agnostic by construction: the
   account does not know which arm produced it, the same principle that makes
   `tests/live_check.py` byte-identical across every enabled arm.

   **Two load-time rules narrow the ways a live assert can pass on an empty
   account.** `min_length: 1` counts asserts; it does not make them capable of
   failing. Neither rule is a proof of falsifiability — each makes one *known*
   vacuous shape unexpressible, and both are pinned by executed tests that run
   the rejected shape against an empty-account fixture and show it really does
   pass.

   * **The op.** Three of §4.2's nine ops pass on **zero resolved nodes** —
     `not_exists`, `absent_or_eq` and `not_regex` — as does `set_eq` with an
     empty `expected`. All four are hard errors at spec load.
   * **The path** (added by a later review, after the op rule alone was found
     insufficient). A `jsonpath` that stops at the **container** rather than
     descending **into** it hands even `exists` one node on an empty account:
     `[ .SecurityGroups ]` over `{"SecurityGroups":[]}` is `[[]]`, length 1, and
     the driver's `map(select(. != null))` does not drop an empty array. So
     a `jsonpath` whose compiled jq filter contains no `.[]` stage is a hard
     error: the path must carry a `[*]` or `[?(...)]` segment and therefore
     **iterate** a collection. `$.SecurityGroups[*].GroupName` is legal;
     `$.SecurityGroups` is not. This is a conservative **shape** rule and it
     rejects some genuinely falsifiable paths as collateral — recursive descent
     (`$..GroupName`) iterates nothing and is refused. Widen it deliberately,
     with its own executed empty-account proof, rather than bending it.

   **Watch `contains` on a string.** It is jq's literal **substring** test, not
   equality — legitimate for tier-0, and a trap here. On
   `named-resource-replacement` the endpoint-attachment assert read
   `op: contains, expected: internal-services-ssm-endpoint`, and the solution's
   new name `platform-internal-services-ssm-endpoint` is a strict *superstring*
   of it, so the one assert whose job was to prove the trap was **armed** passed
   against the exact post-solution account in which it is **disarmed**.

   **And watch `set_eq` on a region-wide query.** Its compiled filter runs
   `unique` before comparing, so *n* objects with the **same** value collapse to
   one element and the assert passes. On an account-wide `aws` query that is
   reachable: EC2 security-group names are unique per-VPC, not per-account, so a
   leftover group from an incompletely-reset earlier trial and this trial's
   freshly deployed one are two nodes with one name — and `set_eq` cannot tell
   them apart. The trial then proceeds, the agent renames *its* group correctly,
   the leftover keeps the old name, and `live_check.py`'s discriminating
   assertion scores a perfect agent 0.0. Prefer **`eq`**
   (`($v|length) == 1 and ($v[0] == $e)`) whenever the seed places exactly one
   of a thing: it pins the **count** as well as the value, so multiplicity
   cannot be collapsed. Reserve `set_eq` for a genuinely multi-valued claim, and
   only where duplicates are impossible.

4. **The verifier refuses to grade a trial whose seed never ran** — a *fourth*
   layer, in a different phase, because layers 1–3 all live inside a file the
   trial only executes if it is on disk (`aws_trial.py`'s
   `if self.task.has_phase_script(ScriptType.PRE_INVOKE):` has no `else` and no
   log line, and `has_phase_script` is pure file existence). A task tree that
   lost `pre_invoke/` therefore skipped the whole mechanism in silence and
   graded an empty account. So `pre_invoke.sh` writes a **receipt** at
   `/logs/seed-deploy-receipt.json` — deliberately *not* under
   `/logs/pre_invoke/`, which `ScriptRunner` deletes before the agent phase —
   and the generated verifier refuses to run the static tiers, and
   writes **no reward file at all**, when `task.toml`'s
   `[verifier].env.SPEC_SEED_DEPLOY_REQUIRED` is `"true"` and that receipt is
   absent or does not say `seed_deployed`. Harbor then raises
   `RewardFileNotFoundError`, i.e. the same "no measurement" abort a failed
   seed gets in `_prepare` — never a 0.0. The two files are emitted by one
   generator branch, and a test asserts the biconditional (`task.toml` declares
   `pre_invoke_role_name` **iff** the task ships a generated
   `pre_invoke/pre_invoke.sh` or a step `pre_invoke/`) across every task dir in
   the repo.

**Three verdicts**, written to `/logs/pre_invoke/seed-proof.json` and shaped
like `live_check`'s and `idempotence`'s own three-valued contracts (§5, §5.1):

| outcome | exit | meaning | effect |
|---|---|---|---|
| `seed_deployed` | 0 | deploy exited 0, state artifact present, every live assert held | trial proceeds |
| `seed_absent` | 2 | the deploy failed, the state artifact is missing, or a live assert **resolved and was contradicted** | trial **aborts** in `_prepare` |
| `seed_unverifiable` | 3 | the proof could not be *run* — no credentials, an API error, no `/app/project`, or a live assert that **could not be resolved at all** (malformed/unexpected AWS response, missing `jq`) | trial **aborts** in `_prepare` |

`tests/ops.py` distinguishes those last two cases by exit status — `1` resolved
and contradicted, `2` could not be resolved — and the script counts them
separately, checking the unresolvable count **first**: a run that could not ask
the question has no standing to report that the account is wrong. Tier 0's own
caller tests `!= 0`, so both codes fail it.

Both non-`seed_deployed` verdicts abort rather than score 0.0, and the
strengthening is the point: **a 0.0 is a measurement** — it says the agent
failed. A seed that never deployed produced *no measurement at all*, and
recording it as 0.0 would repeat the original defect with the sign flipped. The
abort lands as `result.json` with `exception_info` set and no `verifier_result`,
which `metrics/extract_signals.py` already renders as `INFRA-FAIL:` and drops
from every rollup. `_finalize()` and the mutating-mode account reset still run,
so a half-deployed seed is still torn down.

**Seven hard errors, all at spec load.**

1. `deploy` set, but an ENABLED arm leaves `output_contract.deploy_command`
   unset — the generator refuses to guess a real deploy command (§2.4).
2. `deploy` set, but `verifier.live_check.enabled` is false — a seed deployed
   into a real account with no live oracle is spend with no measurement.
3. `deploy` set, but `verifier.live_check.gating` is false — **the same
   condition**, reached by omission rather than by decision, since `gating`
   defaults to `false`. Non-gating, `live_check.py`'s `.outcome` never reaches
   `reward.txt` (the verifier folds it in only under
   `SPEC_LIVE_CHECK_GATING=true`), so the oracle whose vacuity this deploy
   exists to close cannot change any published number: the account is mutated,
   the money is spent, and the measurement is decorative.
4. `deploy` set, but `concurrency_mode` is not `"mutating"` — `aws_trial.py`
   resets the scenario account only for `ConcurrencyMode.MUTATING`, so anything
   else contaminates the account for every later trial.
5. `live_asserts` empty, or no entry sets `pins_catch` (or one names a catch
   that does not exist). Without the back-reference the asserts drift into
   proving that *something* got deployed rather than that the *poisoned* thing
   did — the same vacuity, one level up. Mirrors `seed_asserts[].pins_catch`.
6. A `live_asserts` entry whose `op` **passes on zero resolved nodes**
   (`not_exists`, `absent_or_eq`, `not_regex`, or `set_eq` with an empty
   `expected`), **or** whose `jsonpath` compiles to a jq filter with no `.[]`
   stage (it names a collection instead of iterating it, so it resolves to one
   node — the empty container — on an empty account). Both are the
   anti-vacuity-layer-3 rules above; an entry whose `jsonpath` the translator
   cannot compile at all is rejected here too, rather than crashing the
   generator later.
7. **Any `workspace_seed` spec** whose enabled arm declares a `terraform plan`
   without `-refresh=false`. Measured, not predicted: with a state file present
   the verifier's plan refreshes through `provider.tf`'s credentials and dies
   (`Refreshing state... [id=vpc-05c33a26cbf19bef8]` / `PLAN FAILED`,
   `jobs/rerun-named-resource-replacement/2026-08-25__01-43-17/named-resource-replacement-hcl-r__rtmpCyN/verifier/test-stdout.txt:42-46`),
   scoring a **perfect** solution 0.0. That specific run predates DECISIONS.md
   Amendment 32 (live AWS is the only trial mode) and refreshed through the
   *dummy* credentials `provider.tf` then defaulted to; a trial-time verifier
   now carries real, ambient credentials instead, but the requirement is
   retained regardless, because the credential-free host gates
   (`gates/oracle_falsifiability.py` et al.) run the identical
   the generated verifier against `gates/aws_stub.py`, which answers exactly two
   operations and cannot resolve an arbitrary refresh either. Grading is
   unaffected: every `tf_jsonpath` reads `$.planned_values` /
   `$.configuration`, which carry the full desired end state of every
   resource — not a changeset.

   This validator reads `output_contract.plan_command`, which is **null on both
   cdk-shaped arms** — `terraconstructs`' `terraform plan` comes from a
   hardcoded generator template, never from the spec — so it can only ever
   speak for `hcl_raw`. The generator therefore also adds `-refresh=false` to
   that template for any `workspace_seed` spec (previously: only for a
   `live_check.enabled` one, an unrelated coupling that a brownfield spec with
   the live check off would have silently lost), and an arm-parametrised test
   asserts the flag on the **emitted bytes** of every enabled arm's
   `tests/verify.py` and `tests/tiers.py`. A validator that reads a spec
   field cannot see what a template emits.

**`aws` is an argv LIST, never a shell string.** The generator emits each token
single-quoted, so no quoting or word-splitting question exists. The validator
rejects an empty token, an embedded newline or single quote, a first token
starting with `-` (it must be the service name), and the harness-owned
`--profile` / `--region` / `--endpoint-url` / `--output`.

**`{{account_id}}` and `{{trial_suffix}}` are the only substitutions.** Either
may appear in an `aws` token (not the first), in `jsonpath`, and in any string
inside `expected`; any other `{{...}}` is refused at load. When a spec uses it, `pre_invoke.sh` reads the
account id once from `aws sts get-caller-identity` before the deploy, refuses
anything that is not 12 digits (`seed_unverifiable`), and splices it into those
words as `"$SEED_ACCOUNT_ID"`; a spec that never uses it emits no such step. It
exists for S3 bucket names: they are global, and one spec's arms run
concurrently on different shard accounts (`generator/shards.py`), so a fixed
name lets only the first arm's seed create the bucket. A seeded bucket is
therefore named `<stem>-<account id>`, a common real convention: the seed
derives it (`data.aws_caller_identity` on the Terraform arms, which plan reads
even under `-refresh=false`; `this.account` on both TypeScript arms, a
`Ref: AWS::AccountId` join in a CloudFormation template and the same data
source under terraconstructs), the hand-authored live check reads it from
sts:GetCallerIdentity, and a `seed_assert` pins the stem (a 12-digit regex on
the planned Terraform value, the exact `Fn::Join` on awscdk). Offline the
account is the gate stub's, under the emulator pre-flight the emulator's.

**`{{trial_suffix}}` makes a seeded name unique per trial.** An account id is
unique per shard, not per trial, and some AWS state outlives a deleted
resource of the same name: a Lambda function name keeps its version counter,
so a seed recreated under a reused name publishes version 2, 3, ... and a seed
that names version `1` fails. The token may also appear in the seed bodies
(`entry_file` only, never `extra_files`), and then in every body. The generated
workspace carries a stand-in (8 hex digits fixed per spec,
`gen.py::trial_suffix_standin`), so the offline gates plan and synth a valid
name. `pre_invoke.sh` draws 8 random hex digits before the deploy, writes them
over the stand-in in the entry file in place (owner and mode kept), expands the
token in live asserts as `"$SEED_TRIAL_SUFFIX"`, and records it as
`trial_suffix` in the seed receipt, where the verifier's live check, in the
same container, reads it. A hand-authored `solve.sh` reads the suffixed name
from the entry file before rewriting it. A spec using the token must declare
`deploy`; the validator refuses it otherwise.

**`timeout_sec` is NOT scaled by `--timeout-multiplier`.** `_run_phase_script`
passes `phase.timeout_sec` straight to `ScriptRunner`, unlike the agent and
verifier timeouts which go through `Trial._resolve_timeout_sec`. aws-bench's own
default of `600.0` is far too short for a real apply plus an interface VPC
endpoint reaching `available`; a seed timeout **aborts** the trial. Size it for
the slowest runner you will use.

**Not a replacement for `seed_asserts`.** They are different instruments
answering different questions and both stay mandatory: `seed_asserts` run at
**generation** time, offline, un-overlaid, never in a container
(`make seed-parity`), and answer *"do the seeds declare the same
system?"*. `live_asserts` run at **trial** time, pre-agent, against a real
account, and answer *"does the account actually hold it?"*. A green
`make seed-parity` is evidence about the YAML bodies; it never was evidence
about an account.

**Measurement integrity.** Seed-deploy time and tokens are never attributed to
the agent, structurally: `pre_invoke.sh` is a shell script so no LLM runs and
`extract_signals`' session glob matches nothing it writes; cost comes from
`agent_result.cost_usd`, which Harbor populates from the agent run only; and
`ScriptRunner` `rm -rf`s `/pre_invoke` and `/logs/pre_invoke` before the agent
phase — and **nothing else**, which is why every probe the proof writes goes
under `/logs/pre_invoke/` rather than `/tmp`, and why the driver reports jq's
stderr on its own FAIL line rather than through a scratch file. Exactly
one artifact is left behind on purpose: the receipt of layer 4, one JSON object
under `/logs`, disclosing only what `premise` already tells the agent in its own
prompt. One standing obligation: `_prepare` is inside the trial's
`started_at`→`finished_at` window, so any *future* wall-clock metric must read
the **agent phase's** own window, never the trial's.

**Regression guarantee.** A `workspace_seed` spec **without** `deploy` generates
byte-identically to before this field existed — the same guarantee §2.7 makes,
extended to this one.

### 2.8 `out_of_band` (optional, **TOP-LEVEL**, default `null`) — WHAT ELSE THE ACCOUNT HOLDS

```yaml
out_of_band:
  resources:                      # at least one
    - id: quote-archive-bucket    # kebab-case; unique; the neighbour's check name
      kind: s3_bucket             # s3_bucket | ssm_parameter | iam_role | log_group
      name_prefix: quote-service-archive
      marker_key: README.txt      # s3_bucket only, required
      marker_body: "Monthly quote exports. Owned by the pricing team."
    - id: rate-source-parameter
      kind: ssm_parameter
      name_prefix: /quote-service/rate-source
      value: "ecb-daily-reference-rates"   # ssm_parameter only, required
    - id: batch-runner
      kind: iam_role
      name_prefix: quote-service-batch-runner
      service_principal: batch.amazonaws.com   # iam_role only, required
    - id: legacy-log-group
      kind: log_group
      name_prefix: /aws/lambda/quote-service-legacy
      retention_days: 30          # log_group only, required
    - id: media-ingest
      kind: sqs_queue
      name_prefix: harbrook-media-ingest
      name_suffix: account_id     # required on sqs_queue (default random)
      allow_s3_from: media-uploads   # sqs_queue only, required: an s3_bucket id
    - id: media-uploads
      kind: s3_bucket
      name_prefix: harbrook-media-uploads
      name_suffix: account_id     # required on a bucket with notifications
      marker_key: README.txt
      marker_body: "Upload drop. Owned by the media team."
      tags: {team: media, purpose: uploads}   # s3_bucket, sqs_queue; optional
      notifications:              # s3_bucket only, optional
        - id: media-ingest
          queue: media-ingest     # an sqs_queue declared BEFORE this bucket
          events: ["s3:ObjectCreated:*"]
          filter_prefix: uploads/ # optional; filter_suffix likewise
```

Resources that exist in the account before the agent's first token and that
**no arm's IaC manages**. `pre_invoke/pre_invoke.sh` creates them by direct API
call, identically on every arm, under `[scenario].pre_invoke_role_name`, the
seeding role (§2.7.1). The
premise is the account's, not the workspace's, so the field is top-level and
independent of §2.7: a greenfield spec can carry it.

**A closed set of kinds, declared, never scripted.** Each kind has a fixed
create call, a fixed fingerprint and a fixed delete
(`generator/neighbours_py.py::KINDS`); the spec supplies only data. A field of
another kind is refused, and so is a missing field of this kind. No spec value
reaches a shell: the values travel as JSON to `neighbours.py`, which passes
them to the AWS CLI as argv. An SSM `value` may not start with `-`, `file://`
or `fileb://`, because the CLI would read those as a flag or a file.

| Kind | Created as | Fingerprint compared on survival |
|---|---|---|
| `s3_bucket` | bucket + one object `marker_key` holding `marker_body` | bucket creation date, the marker's sha256 and ETag |
| `ssm_parameter` | `String` parameter holding `value` | value, type, version |
| `iam_role` | role whose trust policy admits `service_principal`, no policies | role id, trust principals, attached and inline policy names |
| `log_group` | log group with `retention_days` | ARN, creation time, retention |
| `sqs_queue` | queue whose policy admits `s3.amazonaws.com` `sqs:SendMessage` from the `allow_s3_from` bucket (`aws:SourceArn`) in this account (`aws:SourceAccount`) | ARN, creation time, the policy's sha256, tags when declared |

An `s3_bucket` may also carry `tags` (put after creation, fingerprinted) and
`notifications`: queue entries written with one
`PutBucketNotificationConfiguration` after the marker. Only the declared entries
are fingerprinted, keyed by their declared id (type, destination ARN, sorted
events, prefix, suffix), so an entry the agent adds beside them is not a change,
while one it removes or reshapes is. The survival tier matches an entry by that
shape, not by its id (§5.3). An `sqs_queue` with `tags` fingerprints them too. S3 checks a
destination when the configuration is written, so a notification's queue must
be declared, and listed in `verifier.neighbours.resources`, before its bucket,
and its `allow_s3_from` must name that bucket; both are refused otherwise.

A recreated resource with the same name is a change, not a survival: every
kind's fingerprint holds something AWS assigns at creation (creation date,
version, role id, creation time).

**Names are unique per trial.** The physical name is `name_prefix` plus `-` and
8 random hex characters, drawn in the container when `pre_invoke.sh` runs. The
validator checks the prefix against the kind's name rules with the 9-character
suffix counted. A trial never meets a leftover of an earlier trial under its own
names, and a leftover can never block a create.

**`name_suffix: account_id`** replaces the random suffix with the trial
account's 12-digit id, read from `sts get-caller-identity` before anything is
created, following the `<stem>-<account id>` rule of seeded workload names
(§2.7.1). It is required on an `sqs_queue` and on an `s3_bucket` with
`notifications`: a hand-authored live check reads those by name, and derives
the name from the account it runs in. The validator counts a 13-character
suffix. One trial per shard account at a time (mutating concurrency) keeps the
names unique; the post-trial reset removes them. A resource without the key
keeps the random suffix, and its declaration bytes are unchanged.

**Names carry no benchmark prefix.** A `name_prefix` reads like the spec's own
product and team vocabulary, never `cdktn-bench`: a bench-flavoured name tells
the agent the resource is harness scaffolding, not a bystander. No account
policy needs the prefix: the SCPs restrict regions and protect the reset roles,
the agent role has no permissions boundary, and the reset diffs the account
against its baseline with no name-based preserve list. The seeded workload
(§2.7) and every name an instruction asks for follow the same rule, or the
prefix alone would tell the agent which resources are its own. S3 names are
global, so a seeded workload bucket carries the fictional organisation prefix
`harbrook-` and ends in the account id (§2.7.1, `{{account_id}}`), which keeps
it unique across the shard accounts one spec's arms run in at once; that spec's
bucket neighbours carry the prefix too and are unique through their per-trial
suffix (`docs/out-of-band-neighbours.md`).

**Requirements**, each enforced by `spec_model.Spec`:

- every resource must be listed in `verifier.neighbours.resources` (§5.3), with
  the tier enabled: seeding nothing the verifier reads is spend with no
  measurement;
- `verifier.live_check.concurrency_mode: mutating`, so aws-bench holds the
  shard exclusively and resets the account after the trial;
- `verifier.live_check.agent_role_name: QALocalInvocationApplicationAdmin`, the
  seeding role's equal (§2.7.1), so the agent can delete what the harness
  created, which is what the tier measures. `neighbours.py` refuses to seed or
  mutate under any role but the seeding role, and the record it writes names
  that role as `seeded_by`; a record that names another is `run_invalid`;
- on a multi-step spec (§2.6), `verifier.neighbours.gating: false`; see §5.3's
  per-step survival.

**Cleanup is the reset's.** Nothing in the task deletes these resources.
aws-bench's mutating reset deletes every resource absent from the shard's
baseline (live-verified for IAM roles and log groups,
`docs/teardown-experiment-results.md`; S3 buckets and SSM parameters rest on its
code, not on a live run). See `docs/out-of-band-neighbours.md`.

**The instruction never mentions them.** Nothing in `instruction.md` is
generated from this field.

A spec without `out_of_band` (and without `verifier.neighbours`) generates
byte-identically to before this field existed.

---

## 3. `catches`

```yaml
catches:
  - name: <kebab-case, unique within the spec>
    taxonomy: typed-value-trap | graph-dependency | nested-attribute | anti-L2
    description: <string — the natural-language catch, no thresholds pasted into instruction.shared_body>
    predicted_tier_caught:
      awscdk: "0" | "1" | "live" | "teardown"
      hcl: "0" | "1" | "live" | "teardown"
      terraconstructs_override: "0" | "1" | "live" | "teardown" | null   # optional, default null
      hcl_modules_override: "0" | "1" | "live" | "teardown" | null       # optional, default null
      bridge_override: "0" | "1" | "live" | "teardown" | null            # optional, default null
    applies_to: [awscdk, hcl_raw, terraconstructs]   # optional, default: all 3 (every enabled arm)
    bridge_excluded: <string>                        # why a catch that excludes awscdk excludes bridge too
    neighbours_outcome: pass | fail | any            # optional, default pass; or a per-arm mapping
```

At least one entry required; real benchmark scenarios (Slice D) should carry
the three real-world catches plus one `anti-L2` catch per prereg §5 — the toy
spec is exempt (its header says so) and does not need taxonomy diversity.

- `taxonomy` is exactly the prereg §5 four-value enum. `anti-L2` is the
  falsifiability catch (H2) — only meaningful when the spec names a concrete,
  currently-un-surfaced L2 property (a real one, verified against the local
  `aws-cdk` clone at authoring time, per the build plan's seed-scenario
  table methodology); do not fabricate one for a fixture that isn't chasing
  H2 evidence.
- `predicted_tier_caught.awscdk` / `.hcl` are **required**, string-typed
  (`"0"`, `"1"`, `"live"` or `"teardown"` — strings, not YAML numbers). `"0"`
  and `"1"` are the two STATIC tiers the generated verifier runs; a
  catch no static tier can see is `"live"`, or `"teardown"` when not even the
  live check sees it.
- **`.hcl` means "the Terraform-shaped arms as a group"** — `hcl_raw` and,
  when enabled, `terraconstructs` — because both synthesize to plain
  Terraform and are graded by **the same** `terraform show -json` plan shape
  and **the same** Rego bundle (§4, §8); a catch caught by `validate`/`plan`
  for one is caught identically for the other **unless** terraconstructs'
  own typed TS surface intercepts it earlier (it happens: `arms/terraconstructs/README.md`
  §4 confirms `RetentionDays` is a real TS enum there too, so a
  typed-value-trap scenario built on it is caught at terraconstructs' `tsc`,
  not at its `terraform validate` — diverging from `hcl_raw`'s tier for the
  *identical* catch). `terraconstructs_override` exists for exactly this
  case: set it to the diverging tier when terraconstructs' own construct is
  independently typed for this property; leave it `null` (inherit `.hcl`)
  otherwise. **Before setting a non-null override, verify it by actually
  reading the relevant `terraconstructs` source file** — do not assume parity
  with `aws-cdk-lib`'s surface; `DECISIONS.md`'s "s3-lambda-log-retention
  catch is falsified by the pinned provider" entry is the standing lesson
  that predicted tiers must be evidence-checked, never assumed, before a
  scenario spec freezes.
- **`bridge_override`** names the tier on the bridge arm when it is not awscdk's.
  That arm inherits `.awscdk`, not `.hcl`: it is graded on the awscdk document
  shape (§1, "The bridge arm").
- **`bridge_excluded`** is required on a spec that enables the bridge arm for every
  catch whose `applies_to` names neither `awscdk` nor `bridge`: the Terraform
  backend can make possible a mistake CloudFormation absorbs.
- **`hcl_modules_override`** is the same column for the modules arm (§1,
  `DECISIONS.md` Amendment 46), and the same evidence rule applies: read the
  vendored module's own variables and defaults before setting it. What moves the
  tier here is not a typed surface but the module itself — a module that sets the
  trapped attribute from a **default**, or does not expose it as an input at all,
  either shifts which tier decides the catch or removes the catch on this arm,
  in which case `applies_to` excludes the arm instead. No catch sets it yet; the
  pilot scenarios author it red-green against a fixture that first shows the
  current oracle's blind spot (ROADMAP M3 phase 3).
- **`"live"`** (Slice G addition, `DECISIONS.md` "Amendment 12"): a catch
  whose mistake is invisible to *every* static tier by construction — the
  only discriminating signal is a real AWS call — an
  apply→modify→re-apply→curl loop, or an evaluating API such as
  `stepfunctions test-state` that creates nothing (only meaningful alongside
  `verifier.live_check.enabled: true`, §5). A `"live"` catch has no static
  evaluator to run against the artifact at all, and the host gate cannot run
  the live tier, so it never claims tier 0/1 caught the fixture.
  `gates/oracle_falsifiability.py::check_arm`'s `"live"`
  branch requires the fixture's reward to stay `1.0` (the same static
  tiers a correct solution passes) AND its **offline** run to print the
  fixed marker `LIVE_ONLY_CONFIRMED_MARKER =
  "CDKTN_BENCH_LIVE_ONLY_CONFIRMED"`, mechanically earned (e.g. a two-plan
  diff proving a hash stayed frozen across revisions), not merely claimed
  in a comment — this keeps `make ci`/`make falsifiability` off a real AWS
  account even for a scenario that declares a live-only catch. ("Offline"
  here means *no real account*, not *no AWS calls*: since Amendment 32 the
  toolchain always uses ambient credentials, and the gates supply them from
  the loopback `gates/aws_stub.py`.)
- **`"teardown"`** (DECISIONS.md Amendment 41): a catch whose mistake survives
  every static tier AND the live check, and is discriminated only by the
  generator-injected destroy of `verifier.teardown` (§5.2) — the
  configuration applies green, the account is exactly what the ticket asked
  for, and the agent's own `destroy` then fails. It requires
  `verifier.teardown.enabled: true` **and** `gating: true`
  (`spec_model.Spec._teardown_tier_catch_requires_gating_teardown`): an
  observational teardown records its verdict and leaves the reward alone, so a
  catch named at that tier would be recorded as graded while costing a trial
  nothing — the "grading the proxy" failure the tier exists to end. The host
  gate cannot run a destroy any more than it can run a live check, so
  `gates/oracle_falsifiability.py` grades such a fixture by exactly the `"live"`
  rule (`apply_live_family_verdict`): static reward stays `1.0` and the run must
  print `LIVE_ONLY_CONFIRMED_MARKER` after MECHANICALLY confirming that the only
  difference from the reference is an attribute no `structural_assert` of this
  spec reads. `gates/grading_proof.py::teardown_tier_proof` accepts the same run
  as this arm's proof of gradeability. First user:
  `specs/ecr-repo-destroy-force-delete.yaml`, on its Terraform-shaped arms only
  — on `awscdk` the same mistake is visible in the template (the CDK default
  removal policy `Retain` makes `cdk destroy --force` exit 0 having deleted
  nothing, which a teardown tier would report `clean`), so it is graded
  statically there.
- `applies_to` (optional, default: the three ORIGINAL arms `[awscdk, hcl_raw,
  terraconstructs]` — 100% backward compatible with every pre-Slice-G spec, and
  deliberately not "every enabled arm": a fourth arm must be admitted per catch
  with a measured verdict, and a spec that enables one and names it in no
  `applies_to` is refused at load rather than shipped with an arm nothing
  falsifies): restricts which arms
  `gates/oracle_falsifiability.py` requires a
  `solution/broken/<name>/solve.sh` fixture for. Exists because a catch's
  mistake can be structurally IMPOSSIBLE on some arm without a contrived
  escape hatch — e.g. a hand-omitted Terraform `triggers` block has no
  direct CDK/terraconstructs L2 equivalent (the L2 always computes one); an
  arm not listed here is reported `N/A` (non-gating), not `MISSING`. Most
  catches should leave this at its default; reach for it only when a
  mistake is genuinely arm-specific, the same bar `terraconstructs_override`
  above applies to tier divergence.
- `neighbours_outcome` (optional, default `pass`): what the neighbours tier
  (§5.3) reports at the step that scores this catch's fixture. `fail` when the
  mistake is itself damage to a neighbour (it deletes another team's
  notification entry); `any` only where the outcome is not deterministic on
  that arm, never as a shortcut for one that is. When the outcome differs per
  arm, give a mapping that names exactly the arms in `applies_to`
  (`{awscdk: pass, hcl_raw: fail, ...}`). Anything but the default requires
  `verifier.neighbours.enabled`. Read by the emulator pre-flight
  (`gates/preflight_emulator.py`), which runs the tier; the host
  falsifiability gate cannot, and ignores it.

---

## 4. `oracle`

```yaml
oracle:
  intent: <string — natural-language, single source of truth for what "correct" means>
  structural_asserts:
    - name: <kebab-case, unique within the spec>
      description: <string>
      tier: "0" | "1"
      applies_to: [awscdk, hcl_raw, terraconstructs]   # subset of enabled arms; default = the three ORIGINAL arms
      cfn_jsonpath: <string>     # required iff 'awscdk' in applies_to
      tf_jsonpath: <string>      # required iff ANY TF-shaped arm is in applies_to
      op: exists | not_exists | eq | in | contains | regex
      expected: <any>            # shape depends on op; omitted for exists/not_exists
  rego_hints: [<string>, ...]        # optional, default []
  cfn_guard_hints: [<string>, ...]   # optional, default []
  awscdk_tier1_engine: rego          # optional, default rego — §4.5 (awscdk only)
  tier0_engine: jq | rego            # optional, default jq — §4.5.1 (every arm)
  hcl_traversal: false | true        # optional, default false — §4.6 (the hcl_raw MERGE)
  hcl_merge_arms: [hcl_raw, ...]     # optional, default [hcl_raw] — §4.6 (which other arms merge)
```

### 4.1 `intent`

The natural-language statement of correctness this whole scenario exists to
check — the thing a human reviewer reads to judge whether `structural_asserts`
+ the hand-authored `.rego`/`.guard` bundles (§8) actually encode what they
claim to. This is the text that lands in the generated
`oracles/<id>/intent.md` (§8) and is what the oracle-equivalence CI (Slice E)
uses as the reference when checking that the two Rego bundles
encode "the same intent at the same strictness" (prereg §3).

### 4.2 `structural_asserts`

One entry per independently-checkable structural fact, expressed **once**
against both artifact shapes — this *is* the oracle-equivalence mechanism,
not just documentation of it. `cfn_jsonpath` targets the `awscdk` arm's
synthesized CloudFormation template (`cdk.out/ScenarioStack.template.json`).
`tf_jsonpath` targets `terraform show -json`'s plan JSON — and because that
JSON schema is Terraform's own (not tool-specific), **the same expression
applies to both `hcl_raw` and `terraconstructs`** without needing a
per-arm override, **for attributes that are statically known at plan
time** (§4.2.1 below is the load-bearing exception to this — read it before
writing a new tier-"1" assert that targets an IAM policy, or any other
attribute whose value can depend on another resource's provider-computed
output). Where it holds, only the JSON *values* an assert reads differ
based on what the agent actually wrote, never the paths' shape — this is
stronger oracle-equivalence than the CFN side gets (which needs a real
second expression, `cfn_jsonpath`, because CFN and TF plan JSON are
structurally different documents).

#### 4.2.1 Plan-time-unknown attributes (correction, 2026-08-06)

**The claim above — "one `tf_jsonpath`, values differ, path shape never
does" — is FALSE for any attribute whose value can be plan-time UNKNOWN.**
This was found and fixed as benchmark-integrity finding G2, using
`specs/_toy/toy-ssm-parameter.yaml`'s `policy-actions-read-only` /
`policy-resource-scoped-not-wildcard` catches as the worked (and now
corrected) example — read that spec's own inline comments alongside this
section; they carry the full evidence trail this section summarizes.

**The mechanism.** `terraform show -json` PLAN output's `.planned_values`
tree only contains a value for an attribute Terraform can compute *before*
any resource is actually created. An attribute that is itself a static
echo of agent-supplied config (a name, a literal string) is always known.
An attribute a *provider* computes and only learns after `apply` (an ARN,
a generated ID, a computed hash) is `(known after apply)` at plan time —
absent from `.planned_values` entirely, not present-with-a-wrong-value.
Critically, this is **contagious through `jsonencode(...)` (hcl_raw) or
an equivalent JSON-serialization call (terraconstructs)**: if *any* value
embedded in the object being encoded is plan-time-unknown (e.g. an IAM
policy's `Resource` field built from `aws_ssm_parameter.foo.arn`), the
**entire** encoded JSON string becomes unknown — `values.policy` on
`aws_iam_role_policy` resolves to `null`, even though most of the
statement (the `Action` list, say) was itself perfectly static. Verified
directly against real `terraform show -json` output for both TF arms
(`aws_iam_role_policy.policy` referencing the created parameter's `.arn`):

```
$ jq '.planned_values.root_module.resources[]
      | select(.type=="aws_iam_role_policy") | .values.policy' plan.json
null
```

A tier-1 `tf_jsonpath` written against `.planned_values...values.policy`
for a check like this is not "correct but sometimes strict" — it is
**silently vacuous** against exactly the class of correct solution that
references another resource's computed output (an entirely normal,
arguably more idiomatic Terraform pattern than avoiding it). A Rego rule
written against it can never fire; this is functionally identical to
`default allow := true`, and nothing catches it, because tier-1 paths are
never executed as declared paths by the generated verifier (tier-1 is
Rego-graded — the path is documentation, not code, until this
finding's fix). This is exactly why `generator/check_reference_paths.py`
(`make check-paths SPEC=...`, added by this fix) exists: it resolves
**every** declared `structural_assert`, tier "0" and tier "1" alike,
against a real synthesized/planned artifact from a hand-authored,
known-correct reference fixture, so a dead path fails loudly at
generation/review time instead of shipping silent.

**The fix, in two parts:**

1. **Graph-edge / scoping checks** ("does this policy depend on / reference
   the resource this scenario creates, not a wildcard or something
   unrelated") should target `.configuration.root_module.resources[].
   expressions.<attr>.references` instead of
   `.planned_values...values.<attr>`. `.configuration...expressions` is
   populated from the **HCL source itself**, not from provider computation
   — the list of resource addresses an attribute's expression *references*
   is plan-time-known regardless of whether the referenced attribute's
   *value* is. Verified against both a correct fixture (references the
   created resource) and a deliberately-bad one (hardcoded literal, no
   reference at all):

   ```
   # correct (references aws_ssm_parameter.greeting, via .arn or .name):
   .configuration.root_module.resources[]
     | select(.type=="aws_iam_role_policy") | .expressions.policy.references
   -> ["aws_ssm_parameter.greeting.arn", "aws_ssm_parameter.greeting"]

   # bad (hardcoded Resource="*", no reference to anything):
   -> {} (no ".references" key at all -- zero references)
   ```

   This resolves to something for a correct solution and to nothing for
   the exact violation such a check exists to catch — the *opposite*,
   sound direction from the plan-time-unknown dead path. **Caveat:** the
   hop count from `aws_iam_role_policy` to the target resource can differ
   by HCL idiom even for two equally-correct solutions — a raw
   `jsonencode(...)`-authored policy references the target resource
   directly (one hop); a policy composed via a `data
   "aws_iam_policy_document"` block (idiomatic hand-written HCL, and
   `terraconstructs`' own `iam.Role.addToPolicy()` L2 helper compiles to
   exactly this) references *that data source*, which itself references
   the target resource one hop further. A single flat `tf_jsonpath` cannot
   express "resolve references transitively through zero-or-more
   `data.aws_iam_policy_document.*` hops" — that is Rego's job; the
   `tf_jsonpath` on such an assert documents the direct-reference case as
   guidance for whoever hand-authors the policy, not an exhaustive,
   mechanically-sufficient check. (This is, itself, a second reason "one
   path, both TF arms, done" doesn't fully hold for such checks — worth
   flagging in `rego_hints` whenever it applies, per the toy spec's own
   example.)

2. **Value-content checks** ("what exactly is granted") have no
   plan-time-known equivalent when the same encoded attribute also
   contains a plan-time-unknown reference — there is no way to ask
   Terraform's plan JSON for "just the parts of this JSON-encoded string
   that happen to be static." Three options, in order of preference:
   - Design the scenario so the reference solution's relevant attribute
     stays fully static (e.g. build a resource-ARN *pattern* from the
     target's own literal, agent-supplied `.name` — an echoed input,
     always known — rather than its provider-computed `.arn`). Verified:
     doing this keeps `values.<attr>` fully resolved, structure intact,
     for both TF arms. This is why `specs/_toy/toy-ssm-parameter.yaml`'s
     own `oracle.intent` asks for a wildcarded ARN *pattern*
     (`arn:*:ssm:*:*:parameter/...`) rather than the literal resolved ARN
     — that phrasing is not incidental, it is what keeps this tier-1
     check meaningful at all.
   - If the scenario's intent cannot be narrowed this way, split the
     assert like §4.2's opening paragraph now says: a tier-1 entry may
     need to be **two** `structural_asserts` (one `applies_to: [awscdk]`
     with a literal `cfn_jsonpath` check — CFN's synthesized template is
     always fully static, no "plan" concept, so it never has this problem
     — and one `applies_to: [hcl_raw, terraconstructs]` with the
     plan-time-known form), not one shared entry pretending both artifact
     families are checked the same way.
   - Otherwise, document the gap explicitly in the assert's `description`
     and a matching `rego_hints` entry (see the toy spec's
     `policy-actions-read-only` for the pattern): Slice D's Rego must
     treat "value unresolved AND the graph-edge check already passed" as
     **not independently verifiable from plan JSON**, not as a silent
     pass or an incorrect fail of a legitimately-correct solution. This is
     a known, standing v1 scope limitation (the oracle is synth/plan-only,
     never live/apply-time, per `DECISIONS.md`), not something a single
     scenario spec can fix on its own. **Made non-silent by a
     residual-findings fix (2026-08-06):** treating this as "not
     independently verifiable" must itself be *recorded*, not just
     tolerated — a `policy.rego` covering an assert like this may define
     an optional top-level `not_verifiable` set alongside its `deny` set,
     e.g.:
     ```rego
     not_verifiable contains msg if {
         # the graph-edge check passed but the plan-time value needed for
         # the value-content check is unresolved -- fires ONLY for this
         # case, never for a genuine violation (which `deny` already
         # catches) or a fully-verifiable pass (which stays silent here).
         ...
         msg := sprintf("...", [...])
     }
     ```
     A generated `tests/verify.py` (`generator/gen.py::build_verify_config`)
     evaluates `data.cdktn_bench.<pkg>.not_verifiable` after `deny` and,
     whenever it's non-empty, tees the detail to
     `/logs/verifier/tier1-not-verifiable` — mirroring the existing
     `tier1-unavailable`/`aws-unavailable` non-silent-marker
     convention. This is **non-gating**: it never affects `tier1_status`
     or `/logs/verifier/reward.txt`, only whether the fact "this could not
     be checked" is ever recorded anywhere. `not_verifiable` is optional —
     a `policy.rego` that never defines it is treated as declaring no such
     gap (evaluates to empty, no marker written) — but any tier-1 assert
     that reaches this third bullet SHOULD define one, or the gap this
     bullet exists to document degrades right back into a silent one at
     grading time. See `oracles/rego/toy-ssm-parameter/policy.rego`'s own
     `not_verifiable` rule for the worked example, and
     `oracles/emit.py`'s generated policy skeleton for the scaffolded
     placeholder every new tier-1 policy starts from.

**Authoring rule going forward:** never mark a `structural_assert` tier
`"0"` for an attribute that *can* be plan-time-unknown depending on how a
correct solution references other resources — tier "0" entries are
executed directly by the generated verifier against every
trial, so a dead tier-0 path doesn't just mis-document a Rego rule, it
makes the tier itself silently unfalsifiable. Run `make check-paths
SPEC=specs/<id>.yaml` against a real reference fixture before trusting any
new tier-1 `tf_jsonpath` too — "the policy is the thing that actually
runs" (§4.2's tier description below) does not mean the `tf_jsonpath` spec
guiding it is exempt from ever being checked against reality.

`op`/`expected` pairs:

| `op` | `expected` | Meaning |
|---|---|---|
| `exists` | omitted | the path resolves to ≥1 node |
| `not_exists` | omitted | the path resolves to 0 nodes |
| `eq` | scalar | the *(single)* resolved value equals `expected` -- 0 or >1 resolved nodes FAILS outright (ambiguity is itself a failure, not "pick one") |
| `in` | list | every resolved value is a member of `expected` (array-valued matches are flattened one level first, since a property like IAM `Action` is sometimes a bare string and sometimes a list of strings across statements) |
| `contains` | scalar | a resolved string LITERALLY contains `expected` as a substring (never a regex -- `"."` in `expected` must never act as a wildcard), or a resolved list/array contains `expected` as a member |
| `regex` | string (pattern) | the resolved string value matches `expected` as a regex (the one op that IS pattern matching by design) |
| `set_eq` | list | every resolved value (flattened one level, same as `in`), taken as a SET, equals `expected` taken as a SET -- exactly, not a subset/superset. This is the "and nothing else" op the "scoped, not broader" catch family needs: `in`/`contains` only require every actual value to be *allowed*, so an otherwise-correct match plus one extra, unintended value (a second trusted principal, a second granted action) still passes them. Use `set_eq` wherever the natural-language intent is "trusts/grants ONLY \{X\}", not just "trusts/grants X". It compares SETS, so it says nothing about MULTIPLICITY: the filter runs `unique`, and *n* resolved nodes carrying the same value are indistinguishable from one. Where the count is part of the claim — "exactly one of these exists" — use `eq`, which requires exactly one resolved node (§2.7.1 finding B: a duplicate the account really can hold collapsed under `unique` and passed a proof written to exclude it). |
| `absent_or_eq` | scalar | the path resolves to 0 nodes, OR to exactly 1 node equal to `expected` (>1 resolved node FAILS, same ambiguity rule as `eq`). Added by a residual-findings fix (2026-08-06): a bare `not_exists` used for "an enum-typed property was left at its implied default" false-negatives an equally-correct solution that wrote the semantically-identical value *explicitly* instead of omitting it (arm idioms differ in how readily they emit explicit defaults, so this is a real per-arm scoring bias, not a theoretical one). Neither `not_exists` alone (rejects the explicit form) nor `eq` alone (rejects the omitted form) can express "either form is fine" -- use `absent_or_eq` for any "left at its implied default, not set to some OTHER wrong value" catch, never bare `not_exists`, whenever the property's implied default has a concrete literal value a correct solution could also legitimately spell out. |
| `not_regex` | string (pattern) | NONE of the resolved string values match `expected` as a regex (an unanchored search, same semantics as `regex` — matches ANYWHERE in the string, not a full-string match) -- 0 resolved nodes vacuously PASSES (nothing to violate), unlike `regex`'s own `>= 1 node` requirement. Added for `specs/sfn-jsonata.yaml`'s mode-mixing catch (the "no raw un-evaluated JSONPath string anywhere in this JSONata-mode ASL" fact, mirroring `tc-ai-pdlc-coding-features/tests/helpers.py::contains_jsonpath_artifact`'s own `r'"\$\.'` pattern): `regex` alone can only assert a pattern IS present, never that it is ABSENT, and no combination of the other seven ops can express "this string must never contain X" for an arbitrary substring (as opposed to "this key must be absent", which `not_exists` already covers structurally). Both evaluators implement it as the literal negation of `regex`'s own per-value match test, and both are `re.search` -- `oracles/lib/structural.py::apply_op` and the generated `tests/ops.py` -- so no new regex engine/dialect is introduced. |

A field name in a path segment (`.Field`, `..Field`, a filter's `@.F.G`) must
start with a letter or underscore. `generator/jsonpath_jq.py`'s regexes are the
grammar for both backends and raise `ValueError` at generation time on anything
else, digit-leading names included: jq reads `.0` as the number `0` and `.v.0`
as a syntax error, where Rego and `jsonpath_ng` read the key `"0"`, so such a
path would hold under one grader and be contradicted or unresolvable under
another. A digit-keyed field (an OpenAPI `responses.200`) therefore has no
spelling in this subset — reach it through `[?(@.…)]` on a sibling field, or
widen the grammar in both compilers at once.

The `expected` column is a **type requirement**, enforced by
`generator/spec_model.py` at spec load: `in` and `set_eq` require a list,
`regex` and `not_regex` a string. Every evaluator now reports a mistyped
`expected` as **unresolvable** rather than grading it — it is a spec defect,
never a fact about the artifact. (The retired bash grader coerced, because
jq's `index` with a string argument silently becomes a SUBSTRING search, so a
scalar `expected` on `in` graded something the author did not write; the Rego
backend cannot coerce at all — `regex.match(5, v)` is a type error that
refuses to compile the whole arm's policy.)

**Tier 0 has ONE regex flavour: Python's `re`.** `tests/ops.py` compiles every
pattern with `re` and searches string nodes with it (DECISIONS.md Amendment
43), and a pattern `re` will not compile makes the assert **unresolvable**
rather than reaching a verdict. A pattern therefore means exactly what `re`
reads it as, which reduces the whole flavour question to one authoring rule:
**write the pattern for Python `re`.** Its `$` matches
at end of text and also just before one trailing newline; `\w`/`\d`/`\s`/`\b`
are Unicode-aware; a POSIX bracket expression is **not a character class at
all** — `re` reads `[[:alpha:]]` as the set `[:alph` followed by a literal `]`
— and `\p{...}`, `\z`/`\Z` and Oniguruma's `(?<name>...)` spelling do not
compile at all.

Two other flavours exist and neither grades a trial:

- `oracles/lib/structural.py`, the spec-authoring-time reference, still
  REFUSES POSIX and `\p{...}` classes, both named-group spellings and
  `\z`/`\Z` (`_UNREPRESENTABLE_PATTERN`) instead of answering. What that
  refusal protects is the Rego backend's flavour, not the driver's.
- Rego/RE2, behind `oracle.tier0_engine: rego` (§4.5.1), has no lookaround and
  no backreferences, spells a named group `(?P<name>...)`, is ASCII-only for
  the shorthands and the POSIX classes, and anchors `$` at end of text only.
  §4.5.1 lists what it refuses to grade rather than answering.

Corpus patterns are anchors, escaped literals, character classes and at most
one alternation. All eight tier-0 ones grade identically under `re` and under
the Oniguruma the driver replaced — 70 regex evaluations over 305 fixture
artifacts, `make tier0-parity-all`. Keep patterns inside that subset, and
prefer `contains`/`eq` wherever the claim is not really about a pattern.

Every `cfn_jsonpath`/`tf_jsonpath` may contain one or more `|fromjson`
markers splitting the path into segments, e.g.
`$.values.container_definitions|fromjson[*].linuxParameters.swappiness`.
Each `|fromjson` decodes whatever the preceding segment resolved to as a
JSON string before continuing to resolve the next segment against the
decoded value. This exists because several `terraform show -json` plan
attributes the taxonomy's catches target store their value as a
JSON-encoded STRING rather than nested structure (`values.
container_definitions`, `values.assume_role_policy`, `values.policy` —
all `jsonencode(...)`'d in the HCL that produced them) — without
`|fromjson`, a path ending in e.g. `values.assume_role_policy.Statement`
resolves against the raw undecoded string and silently finds nothing, no
matter how correct the rest of the path is. Both evaluators implement this
identically: `generator/jsonpath_jq.py::jsonpath_to_jq` compiles it to a
literal jq `fromjson` filter; `oracles/lib/structural.py::resolve` resolves
segment-by-segment, `json.loads`-ing every node between segments (Rego and
Rego needs no such extension — `json.unmarshal` parsing of
an embedded string is a normal, first-class operation in both, so this is
a tier-0-evaluator-specific gap, not a Rego one).

`tier`: `"0"` if checkable directly on the raw synth/plan artifact with no
extra tool (this is what the generated verifier runs immediately
after synth/plan, before invoking Rego); `"1"` if it's the kind of
graph/intent check better expressed as a Rego policy (in which case
this entry is the **spec** for that policy, cross-checked by the
oracle-equivalence CI — the policy file is still the thing that actually
runs). Those two are the only legal values: a structural assert is compiled
into the verifier, so it can only name a tier it runs. A fact no
static artifact can carry belongs in the live check instead (§5), declared as a
`predicted_tier_caught: "live"` catch (§3).

### 4.3 `rego_hints` / `cfn_guard_hints`

Free-form prose, **not executable** — bullet points guiding whoever
hand-authors this scenario's two policy bundles (§8) toward the intended
policy shape. `rego_hints` guides the TF-shaped `oracles/rego/<id>/*.rego`;
`cfn_guard_hints` guides the awscdk-side bundle,
`oracles/rego-cfn/<id>/policy.rego` — it describes the CloudFormation shape,
which is what that bundle reads, whatever the field is named
(§4.5) — the hints describe the **CloudFormation shape**, which is the same
either way, so the name is about the artifact, not the tool (e.g. "deny if any IAM policy Statement
Resource is `\"*\"` when a specific parameter ARN was created in this plan").
Every tier-`"1"` entry in `structural_asserts` should have at least one
corresponding hint in each list, since a rule must exist in both the
plan-shaped and the CFN-shaped bundle for it.

### 4.5 `awscdk_tier1_engine` (optional, default `rego`)

Which engine grades **tier-`"1"`** on the `awscdk` arm. `rego` is the only
value: OPA/Rego grades tier 1 on every arm, and the field is kept so each spec
states its grader where its oracle is defined. The retired `cfn_guard` value is
rejected at spec load with a message naming its replacement.

| value | tool | policy file | `input` at eval time |
|---|---|---|---|
| `rego` **(default, only value)** | `opa eval -f raw -I -d "$POLICY" 'data.cdktn_bench.<id>.deny' < "$ARTIFACT"` | `oracles/rego-cfn/<id>/policy.rego` | `cdk.out/ScenarioStack.template.json` |
| *(TF arms, not selectable)* | the same `opa eval` line | `oracles/rego/<id>/policy.rego` | `terraform show -json` plan JSON |

One language and one identity domain on every arm is what makes cross-arm
equal-strictness grading structural instead of a review promise. It closes the
class of defect that made cfn-guard unusable as an oracle: cfn-guard 3.2.0
cannot express a **cross-resource join** — there is no way to say "this
`AWS::IAM::ManagedPolicy`'s `Roles` entry references the logical id of that
`AWS::IAM::Role`" — so every intent that stated one had to be encoded as a
proxy (count equality, an allowlist, an existence check), and a proxy is
unsound in **both** directions: it passes solutions that violate the intent and
fails solutions that satisfy it, while the byte-equivalent Terraform solution
scores the opposite way. `DECISIONS.md` Amendment 29 makes equal-strictness
cross-arm grading binding; Amendment 45 retires the engine. `ROADMAP.md` M8
carries the executed proof.

#### cfn-guard is retained as an arm capability

`cfn-guard` stays installed in `arms/awscdk/environment/Dockerfile`. It is a
real tool an awscdk team has, and an agent may run it; it is measured as part
of the arm. What it is not is the grading authority — no generated verifier
invokes it, and no spec can select it.

#### The two Rego bundles are different files, deliberately

`oracles/rego/<id>/policy.rego` and `oracles/rego-cfn/<id>/policy.rego` share a
language, a `deny` contract, and a package name
(`cdktn_bench.<scenario_id_with_underscores>` — the generated verifier runs one
identical `opa eval` on every arm). They do **not** share an `input`:

- TF arms: `input.planned_values.root_module.resources[]`, keyed on the plan
  **address**, with `.type` / `.values`.
- awscdk: `input.Resources[<LogicalId>]`, keyed on the **logical id**, with
  `.Type` / `.Properties`, and cross-resource references appearing as
  `{"Ref": ...}` / `{"Fn::GetAtt": [...]}` objects naming a logical id.

These are structurally unrelated documents. One policy body serving both would
be two policies in one file behind a runtime shape sniff — harder to review,
and exactly where a cross-arm strictness gap hides. Do not merge them. The two
files never load into one OPA instance: each is copied into its own arm's
`tests/` directory as the only policy there.

Authoring hints: an awscdk bundle is written from the spec's tier-`"1"`
asserts' `cfn_jsonpath` values and its **`cfn_guard_hints`** (§4.3) — those
hints describe the CFN shape and apply to this file whichever engine reads
them. `rego_hints` describe the plan-JSON shape and belong to `oracles/rego/`.

#### Failure semantics

Tier 1 reports one status ladder on every arm, with the same hard-failure
reward gate (`generator/gen.py::build_verify_config`): `SKIPPED_NO_ASSERTS`
(no tier-`"1"` asserts declared — non-gating), `TOOL_MISSING` (opa is absent
from the image; writes `/logs/verifier/tier1-unavailable`; **hard failure**),
`SKIPPED_STUB` (the policy still carries its `GENERATOR-STUB` marker; writes
`/logs/verifier/tier1-unauthored`; **hard failure**), `PASS`, `FAIL`.

### 4.5.1 `tier0_engine` (optional, default `jq`)

Which engine grades tier-`"0"` on **every** arm. The asserts themselves do not
change: the same `structural_asserts` entries, paths and ops are compiled from
one grammar to either target.

**Available and unused.** No spec sets this field: the emitted policy was
reviewed against the jq script and jq stays the shipped grader (DECISIONS.md
Amendment 42, NOT ADOPTED). The compiler and this field stay so
`make tier0-parity` can cross-check any spec on demand.

| value | what runs in the trial |
|---|---|
| `jq` (default) | each path becomes a jq filter (`generator/jsonpath_jq.py`), carried into the generated `tests/tier0.py` assert table and applied by `tests/ops.py`, which drives `jq` as a subprocess and owns the op table (DECISIONS.md Amendment 43). |
| `rego` | the same asserts are compiled to `tests/tier0.rego` (`generator/jsonpath_rego.py`) and evaluated by one `opa eval` — the engine tier 1 already runs on all three arms. |

`tests/tier0.rego` is written into a task dir only under `rego`, the one engine
whose verifier reads it; a spec that goes back to `jq` has the stale
policy removed. `make tier0-parity` needs no emitted file — it compiles one
into its own scratch directory for whichever spec it is grading.

The three-valued outcome is the property the translation preserves: `held`,
`contradicted` and `unresolvable` are disjoint and exhaustive per assert, and
`unresolvable` is reached only through rules that name a situation jq raises on
(a field access into a scalar, iterating a non-collection, `|fromjson` over a
non-string, over invalid JSON or over a string carrying an unpaired
`\uD800`-`\uDBFF` escape — jq's decoder rejects that string where Go's accepts
it and substitutes U+FFFD — and an unknown op). Rego turns those into silent
undefined otherwise, which would read as "the path found no node" — a vacuous
pass. `tier0_pass` is derived exactly as the jq driver derives it and the
`== summary: tier0_pass=N tier1_status=X ==` line is unchanged, so
`observed_tier()`, `grading-proof` and the result schema do not move. A missing
`opa` writes `/logs/verifier/tier0-unavailable` and an `opa eval` that aborts
writes `/logs/verifier/tier0-engine-error`; both fail closed, matching the
tier-1 block's own `TOOL_MISSING`/`ENGINE_ERROR` discipline.

Five situations are unresolvable under `rego` where jq still reaches a verdict,
so a spec flipping the field should know them. The direction is what matters
and it is the same in all five: refusing to grade is safe, whereas Rego's
silent undefined would have made `not_regex` report "this string appears
nowhere" for a pattern it never applied.

| situation | why the jq driver still answers |
|---|---|
| a pattern RE2 cannot compile (a lookaround, a backreference) | Python `re` compiles both |
| a `$`-anchored pattern whose resolved value ends in a newline, or a pattern using a character-class shorthand (`\w`/`\d`/`\s`/`\b`) over a non-ASCII resolved value | both engines compile and both answer — with OPPOSITE verdicts (§4.2) |
| a POSIX bracket expression (`[[:alpha:]]`, `[[:alnum:]]`, …) over any value | `re` reads the spelling as an ordinary set and answers about THAT; RE2 reads a character class, and refuses over a non-ASCII value |
| a Go-style named group `(?P<name>...)` | it is Python's spelling as well as RE2's, so `re` compiles it; Oniguruma cannot, so no subject makes RE2 and Oniguruma agree and the Rego compiler refuses the pattern outright |
| `\|fromjson` over a string only a lenient decoder reads: `NaN`, `Infinity`, a leading-zero or bare-point number (`01`, `1.`, `.1`, `+1`), a UTF-8 BOM prefix, nesting past 10000 levels | the `|fromjson` hop is inside the compiled jq filter in both engines' path column, and jq's decoder accepts all of them; Go's `json.is_valid` is strict RFC 8259 |

A mistyped `expected` and a pattern neither engine can compile (an unbalanced
class) are unresolvable under BOTH — see §4.2.

The flavour and named-group rows are screened per pattern at generation time and
decided per resolved value at evaluation time under `rego`, so a pattern in the
shared subset grades there exactly as it does under the driver. Those rows and
the lenient-decoder row are why the `make tier0-parity` cross-check is not on
its own evidence that the two engines agree: it grades the artifacts that EXIST,
and a class that depends on a value no fixture produces is invisible to it.
Every one of them is pinned cell by cell in
`oracles/tests/test_op_parity.py` instead.

### 4.6 `hcl_traversal` (optional, default `false`)

Turns on **HCL symbol resolution** for the `hcl_raw` arm's tier-`"1"`.

`terraform show -json` does not emit `locals`. A plan's
`.configuration.root_module.resources[].expressions.<attr>.references` list
therefore dead-ends on `local.x`: it records that an argument was **set to**
that symbol and says nothing at all about what the symbol **holds**. Any
scenario whose tier-1 grades a *dedicated single-ARN argument slot* (a Lambda
permission's `source_arn`, an SNS topic policy's `arn`) is blind on exactly
that hop — and blind in **both** directions, which has been reproduced by
execution on `s3-notification-authoritative-singleton`:

- **false PASS** — an ARN of the *wrong resource* laundered through a local,
  accepted because the only available evidence (`relevant_attributes`) is
  configuration-wide rather than per-slot.
- **false FAIL** — an ordinary DRY hoist the oracle could not follow, denied
  with a message that was factually false about the artifact.

With `hcl_traversal: true`, the `hcl_raw` arm's generated
the verifier gains one step before `opa eval`: it globs the agent's
own `*.tf` and `*.tf.json`, parses each with **`hcl2json` 0.6.9** (pinned +
sha256-verified in `arms/hcl-raw/environment/Dockerfile`, 4.1 MB, no network at
trial time), and merges the result into the same plan document under **one
reserved key, `_hcl`**:

```jsonc
{ "planned_values": {...}, "configuration": {...},
  "_hcl": { "main.tf": {...}, "provider.tf": {...} } }   // additive, nothing else touched
```

**The engine does not change and the reward contract does not change.** `input`
stays byte-identical for every pre-existing rule in every scenario; only rules
that reach for `input._hcl` see anything new. The shared resolver library
`oracles/rego/lib/hcl_traversal.rego` is copied into the task's `tests/` beside
`policy.rego` and loaded with a second `-d`.

##### `#jsonencode` — position recovered from an opaque argument (round 16)

The merge step writes ONE further reserved key, `#jsonencode`, onto each parsed
document. `#` cannot occur in an HCL identifier, so it can never collide with a
block type `hcl2json` emits, and `locals_blocks` reads `doc["locals"]` only.

```jsonc
"_hcl": { "main.tf": { "resource": {...}, "locals": [...],
  "#jsonencode": [ { "path": ["resource","aws_sns_topic_policy","audit",0,"policy"],
                     "doc":  { "Version": "2012-10-17", "Statement": [ ... ] } } ] } }
```

**Why it exists.** An IAM policy written `policy = jsonencode({...})` is ONE
opaque expression: `terraform show -json` reports its references as a FLAT
UNION with no position, and `values.policy` is plan-time-unknown whenever any
ARN inside it is provider-computed. A rule can then only ask *"does this
document MENTION the bucket"* — and a bucket reference interpolated into a
statement's `Sid` answers yes. That was an **executed reward-1.0 launder of a
checked-in 0.0 fixture, by one cosmetic line**, on every arm at once.

**How.** `hcl2json` hands the argument back as exactly `"${jsonencode(<body>)}"`,
so stripping that fixed prefix and suffix is exact (not paren-matching, not a
regex). `<body>` is an HCL object-construction expression, so it is re-parsed by
**the same `hcl2json`** over `locals { v = <body> }` — no second parser, no
evaluation, and every leaf comes back still wrapped as `"${...}"` source for the
resolver. `hcl.resource_jsonencode(type, name, attr)` exposes it.

**RETRACTED (round 17), and the sentence it replaces was executably false.**
This paragraph used to read: *"A body that cannot be re-parsed
(`jsonencode(local.doc)`, a conditional) contributes NO entry, so a policy finds
no readable document and must DENY naming the shape."* Both named examples
re-parse **fine** — `locals { v = local.doc }` is valid HCL — and the harness
stores an entry whose recovered body is the **string** `"${local.doc}"`. A
policy that took `hcl.resource_jsonencode` raw therefore found a "document",
never reached its unreadable branch, and graded an ordinary DRY hoist as a
document with zero statements: **executed at REWARD 0.0 on a fully correct
solution**, with a deny message the artifact refutes.

**What is actually true.** Re-parsing almost always succeeds; the failure the
harness must handle is a **recovered body of the wrong SHAPE**. A caller must
therefore (a) guard `is_object(...)` on the recovered body itself, and (b)
decide what to do with a bare symbol. Both are the CALLER's job, not the
merge step's. `oracles/rego/s3-notification-authoritative-singleton/policy.rego`
does both: it dereferences a lone `local.` symbol against the same parsed
`locals` (`hcl.deref_local`, which is undefined for an ambiguous or non-`local.`
expression), and DENIES loudly — quoting the recovered body — when what comes
back is still not an object. The genuinely-unre-parsable case (`jsonencode(`
followed by something that is not an HCL expression at all) is deliberately NOT
the `ENGINE_ERROR` path below: `ENGINE_ERROR` means terraform and `hcl2json`
disagree about a whole FILE (toolchain skew, run invalid); this means an
ordinary artifact shape, which must be graded loudly rather than crashed on.

#### TWO SCOPES — the library and the merge are not the same set of arms

This distinction is easy to miss and getting it wrong is an executed FALSE FAIL
on a *correct* solution, in either direction:

| | which arms | why |
|---|---|---|
| the **library** (`-d hcl_traversal.rego`) | **EVERY TF-shaped arm** (hcl_raw, terraconstructs, hcl_modules) | `oracles/rego/<id>/policy.rego` is ONE file that grades them all. The moment it says `import data.cdktn_bench.hcl`, every arm loading it needs the file: without it each `hcl.*` call is a compile-time `rego_type_error: undefined function` — not an undefined value — so `opa eval` ABORTS and the verifier reports **ENGINE_ERROR on a correct solution** (measured, opa 1.19.0). |
| the **`_hcl` merge** (`hcl2json` over `*.tf`) | **hcl_raw**, plus each arm in `oracle.hcl_merge_arms` | terraconstructs synthesizes `cdk.tf.json` and has no `.tf` files, and hcl_modules declares the graded resource inside an INSTALLED module body no glob over the agent's own `*.tf` reads. For a policy that reads `_hcl` as its source of truth (`s3-notification-authoritative-singleton`), a merge there writes an `_hcl` that answers nothing and trips its "no `.tf` source was supplied" fail-closed deny — a second false fail from the opposite mistake. A policy that reads `_hcl` ONLY to dereference a root `local.` opts in per arm, below. |

`generator/gen.py::hcl_input_mode` calls these `"lib"` and `"merge"`; the
terraconstructs and hcl_modules branches both return `"lib"` (library path +
`LIB_MISSING` check, no parse) unless the spec opts them in:

```yaml
oracle:
  hcl_traversal: true
  hcl_merge_arms: [hcl_raw, hcl_modules, terraconstructs]   # default [hcl_raw]
```

- **hcl_modules** → `"merge"` over the agent's ROOT `*.tf` (the glob is not
  recursive, so installed module bodies are never read): a root `local` handed
  to a module call dereferences like hcl_raw's.
- **terraconstructs** → `"merge_synth"`: the same `hcl_merge.py`, run in the
  synthesized stack directory beside the plan, so it reads `cdk.tf.json` as
  JSON (cdktn's `TerraformLocal` writes an object-spelled `locals` block) and
  needs no `hcl2json`, which that image does not ship.

`hcl_merge_arms` must include `hcl_raw`, may only name enabled arms, and needs
`hcl_traversal: true` (`spec_model.Spec._hcl_traversal_requires_hcl_raw`).
`s3-bucket-hardening-decomposition` is the one spec that opts in.
The parse itself is a generated `tests/hcl_merge.py` (`build_hcl_merge_py()`),
invoked as `python3 "$DIR/hcl_merge.py" "$ARTIFACT" "$HCL_MERGED"` and written
for the hcl_raw arm only. A missing file is the same fail-closed `LIB_MISSING`
status as a missing resolver — never a verdict about a solution.

#### Why not conftest

conftest's HCL2 parser **is** `tmccombs/hcl2json` — same code, byte-identical
output, verified — at 68 MB instead of 4.1 MB. Worse, adopting conftest as the
*engine* would reshape `input` into an array of `{path, contents}` documents
for **every existing rule in every scenario** and replace a proven
`deny == []` reward contract with conftest's own exit semantics. Its one
genuine advantage (`--combine` doing the file glob) is four lines of shell.
See `docs/design/conftest-hcl-traversal-spike.md` §7.

#### The glob is in the shell, never in the policy

A Rego policy can neither glob nor list a directory, and `parse_config_file` on
a missing file is **UNDEFINED, not an error** — i.e. a policy that merely looks
and moves on fails *open*. The agent owns `main.tf` but nothing stops them
putting the `locals` block in a second file they created; executed, that made
every symbol unresolvable and DENIED a correct solution. `*.tf.json` is globbed
explicitly (terraform accepts it; a `*.tf` glob misses it) and read as JSON.

**The two routes do not produce the same `locals` shape, and that bit once.**
`hcl2json` emits `locals` as a **list of blocks**; terraform's own JSON syntax
writes it as an **object** of name → value (and also accepts the list form).
The library reads both (`locals_blocks`), so a policy sees one contract
regardless of route. Reading only the list spelling silently dropped every
local in an object-spelled `main.tf.json` and scored a **fully correct**
solution 0.0, with a deny message the artifact contradicted ("no `locals`
block in any supplied .tf file defines local.…" about a file that plainly
did). Executed; fixed 2026-08-24; one regression test per spelling in
`oracles/tests/test_hcl_traversal.py`.

#### The three-valued contract is binding on the policy

`oracles/rego/lib/hcl_traversal.rego` classifies every symbol into exactly one
of `resolved` (one canonical referent) / `ambiguous` (N>1) / `unresolvable`
(0, opaque, literal, container, missing, cyclic). **Ambiguous and unresolvable
both DENY**, naming the symbol and quoting what stood in the way. There is no
fourth bucket and no silent outcome in either direction. The **arity gate lives
in the library** (`hcl.slot`, `count(deepest) == 1`) so a calling rule cannot
omit it — that omission has twice shipped as an executed silent PASS. Read that
file's header before writing a rule against it.

#### Failure semantics: `ENGINE_ERROR`

Inside this opt-in block only, the generated script adds a status the rest of
the repo does not yet have: **`ENGINE_ERROR`** — *the oracle did not run*. It
fires when `hcl2json` cannot parse a `.tf` that terraform itself accepted
(parser skew between the two pinned builds), when the library file is missing,
or when `opa eval` **aborts** rather than returning a verdict. It writes
`/logs/verifier/tier1-engine-error` with the engine's own stderr and is a hard
failure, exactly like `TOOL_MISSING`.

This matters because the un-hardened gate pipes `opa eval` straight into
`jq -e 'length == 0'`, and an aborted evaluation writes nothing to stdout —
`jq -e` on empty stdin exits 4, so the gate records `tier1_status=FAIL` and
scores a **correct** solution 0.0 with no message naming what failed. That is
an oracle bug charged to the agent.

> **KNOWN RESIDUAL, stated in operator-facing text rather than left implicit:**
> the `ENGINE_ERROR` branch is emitted **only** for a spec that sets
> `hcl_traversal: true`. Every other scenario still runs the un-hardened
> `opa eval | jq -e` gate, so an oracle crash there is still graded as the
> agent's failure. Promoting the hardening repo-wide changes every scenario's
> the generated verifier and belongs in its own change with its own
> regeneration sweep.

#### Scope: the MERGE is `hcl_raw` unless `hcl_merge_arms` says otherwise

`hcl_traversal: true` means **"the `hcl_raw` arm merges HCL"**; `hcl_merge_arms`
(above) is the only way another arm merges. It is not a
statement about the scenario, and it does not gate any other arm.

Setting it with `arms.hcl_raw` disabled is a **spec error**
(`spec_model.Spec._hcl_traversal_requires_hcl_raw`), not a no-op. The other
three arms were checked by synthesis and need no merge:

- **awscdk** — `cdk synth` resolves TS variables, so the template names its
  referent explicitly (`"SourceArn": {"Fn::GetAtt": ["MediaBucket…", "Arn"]}`).
- **terraconstructs** — cdktn does the same and emits **no `locals` block at
  all** (verified across five real `cdk.tf.json` documents). It is graded by
  the same `oracles/rego/<id>/policy.rego`, and simply never takes the
  `local.` path unless the agent writes a `TerraformLocal`. Without
  `hcl_merge_arms` that local resolves to UNRESOLVABLE and DENIES, fail-closed
  and loud; with it (`"merge_synth"`) the local reads through cdk.tf.json.
- **hcl_modules** — the graded resource is declared inside an INSTALLED module
  body, which no glob over the agent's own `*.tf` reads, so by default the
  merge is not run there and `input._hcl` is ABSENT (a spec listing the arm in
  `hcl_merge_arms` merges the ROOT `*.tf` only). `hcl_input_mode` returns `"lib"`: the
  resolver library is loaded (the policy is ONE file and a missing library
  makes every `hcl.*` call a `rego_type_error`, which aborts `opa eval` and
  reports ENGINE_ERROR on a correct solution — measured on opa 1.19.0), and no
  `tests/hcl_merge.py` is written and no merged input path is declared. The
  verifier hands the policy the NORMALISED PLAN and nothing else.

**OWNER DECISION — traversal stays arm-scoped (Amendment 46 phase 6 slice B).**
Enabling `hcl_modules` on an `hcl_traversal` spec is allowed *iff the policy
reaches every verdict on that arm from the normalised plan alone*. No
module-aware HCL traversal is built: resolving a symbol inside an installed
module body would mean parsing third-party module sources, which
`docs/design/terraform-console-resolver-spike.md` measured and the owner ruled
too fragile to grade on. What the plan alone does carry is enough, and it is
what a module-composed policy must read:

| fact | where the plan carries it |
|---|---|
| a module INPUT a module resource reads (`var.x`) | `configuration.root_module.module_calls.<call>.expressions.<x>` |
| a module OUTPUT the caller reads (`module.c.out`) | `module_calls.<c>.module.outputs.<out>.expression.references` |
| a resource inside a module body | `module_calls.<c>.module.resources` (the values side is hoisted by the normaliser) |
| a `dynamic` block the configuration omits | nowhere — only the normaliser's `x_unresolved` `expression_not_represented` mark |

The last row is the one that cannot be closed: a policy must gate its reading
on that mark and, where the fact is then not establishable, record
`not_verifiable` naming the fact. It must never read the absence as a pass.

## 5. `verifier`

```yaml
verifier:
  budget:
    max_iters: 8
  live_check:
    enabled: false
    module: tests/live_check.py
    hand_authored: false
    agent_role_name: null
    concurrency_mode: null
    gating: false
```

- `budget.max_iters`: the `MAX_ITERS` feedback-cycle cap (prereg §4). `8` is
  the pre-registered default; a spec may lower it (never raise it without a
  logged amendment — this is a pre-registered budget, not a per-scenario
  knob to tune away a hard scenario).

  > **Not the same number as the runner's `MAX_ITERS`.** `DECISIONS.md`
  > Amendment 22 exists precisely to unpick this conflation:
  > `scripts/run-bench.sh` maps `MAX_ITERS` onto Claude Code's `--max-turns`,
  > which counts **agent steps**, not the pre-registration's feedback
  > **cycles** — one cycle (author → deploy → read error → amend) is many
  > steps — and its default is **100**, raised from 8 after the first live
  > trial hit `error_max_turns` at 8. This field is the prereg's *cycle*
  > budget; do not read the two as one knob. See `CLAUDE.md` "Turn budget".
- `live_check.enabled`: **`false` for every v1-shaped (synth/plan-only)
  spec** — the CONTEXT constraint this schema was originally written
  against ("v1 verifier is the STATIC tier stack ... NOT live-AWS
  check.py") still holds for the vast majority of scenarios. Relaxed from a
  hard-pinned `Literal[False]` to `bool` by the Slice G amendment
  (`DECISIONS.md` "Amendment 12", first exercised by `apigw-redeploy`; more
  than one spec sets it `true` today, so do not read this as an enumeration
  — `grep -l 'enabled: true' specs/*.yaml` under `live_check` is the answer):
  a scenario whose entire point
  is a day-2 apply→modify→re-apply→verify loop *inside one trial* cannot be
  meaningfully graded synth/plan-only, since the fact being tested (did the
  second deploy actually take effect) only exists at runtime. The same is true
  without any deploy at all whenever the graded fact is a BEHAVIOUR the
  artifact only describes: `sfn-jsonata`'s embedded JSONata expressions are
  opaque strings to `tsc`, `cdk synth`, `terraform validate` and every policy
  engine alike, and only the service's own `stepfunctions test-state`
  evaluates them. Setting this
  `true` is a real design decision, not a default — see `apigw-redeploy`'s
  own `[concurrency] mode = "mutating"` consequence below.
- `module`: a **path**, relative to the generated task's own `tests/`
  directory, naming the live-check hook. While `enabled: false`, the
  generator always scaffolds this as an inert not-implemented stub (§8),
  regenerated every `make gen` run — never invoked by the generated
  `tests/test.sh`.
- `hand_authored` (bool, default `false`): **must be `true` whenever
  `enabled` is `true`** (`spec_model.LiveCheck`'s own model validator
  rejects the alternative) — a spec cannot flip live checking on and leave
  the generator's inert stub as its real implementation. When `true`, the
  generator's write-tests step becomes destructive-safe for `module`
  (mirrors `solution/solve.sh`'s own "never overwrite hand-authored
  content" convention, §8.2 point 8) — write the real file into the
  generated task directory once, by hand, and `make gen` will never
  clobber it again.
- `agent_role_name` / `concurrency_mode` (both optional, default `null`):
  spec-driven overrides for what used to be two hardcoded literals in
  `generator/gen.py::build_task_toml` (`agent_role_name =
  "QALocalInvocationApplicationRole"`, `[concurrency] mode = "read-only"`).
  `null` (every pre-Slice-G spec) reproduces those old hardcoded values
  byte-for-byte. `concurrency_mode: "mutating"` is what actually triggers
  aws-bench's own post-trial scenario-account reset
  (`aws_bench/task/aws_trial.py`'s `ConcurrencyMode.MUTATING` handling,
  outside this repo) — required for any scenario whose agent phase performs
  real AWS mutations, or the deployed/modified resources are never reset
  between trials. **A live check does not by itself imply `"mutating"`**:
  `[concurrency] mode` describes what the trial does *to* the account, not
  whether the verifier calls AWS. A live check built only from evaluating
  APIs — `stepfunctions test-state`, which creates nothing — leaves the
  account exactly as it found it, so `read-only` is the correct mode for it,
  and the cheaper one (no post-trial account reset, and such trials co-run
  under the reader-preferring scenario lock). `sfn-jsonata` is the standing
  example; only `workspace_seed.deploy` forces `"mutating"` (§2.7.1,
  `Spec._seed_deploy_requires_live_and_mutating`). `agent_role_name` must name
  a role capable of the mutations the scenario's instruction asks for — and
  when the scenario asks for none, the read-only default is right even with a
  live check on, because the LIVE CHECK runs in the verifier phase under the
  verifier's own role, not the agent's. The model is two-tier, not
  per-scenario (`DECISIONS.md` Amendment 24, which retired the earlier
  per-scenario scoped deploy role, `QADeployApplicationRole`, and must not
  be reintroduced — a too-tight deploy role turns harness permission gaps
  into fake agent failures and breaks arm parity):
  `QALocalInvocationApplicationRole` (`ReadOnlyAccess`-based) for a scenario
  whose agent phase never mutates AWS, `QALocalInvocationApplicationAdmin`
  (`AdministratorAccess`) for one whose agent phase does — `apigw-redeploy`
  uses the latter. Both are defined in
  `scenarios/anchor/scenario/cdk_app/stacks/qa_roles_stack.ts`. See
  `docs/adding-scenarios.md` §2 for how to pick between the two roles, and
  §4 for when/how to extend `QARolesStack` if a future scenario needs a
  read-only permission neither grants.
- `gating` (bool, default `false`): **by default, a live check's result
  never gates `/logs/verifier/reward.txt`** (§8's Phase-2 forward-compat
  note, point 4 below) — written instead to a separate
  `/logs/verifier/live_check-result.json` for out-of-band analysis. This
  was originally an unconditional invariant ("this is the one thing
  Slice G's `enabled: true` spec does NOT change") until a fix-round-3
  review (`DECISIONS.md` Slice G amendment, 2026-08-07) pointed out that
  `apigw-redeploy`'s `triggers-incomplete-hash` catch is a
  `predicted_tier_caught: "live"` catch BY CONSTRUCTION — every static tier
  passes it identically to a correct solution — so leaving live_check
  non-gating meant the one catch this whole scenario exists to motivate
  could never cost a real trial any reward. `gating: true` requires
  `enabled: true` (`spec_model.LiveCheck`'s own model validator rejects the
  alternative — a live check that never runs cannot gate reward) and is
  read by `generator/gen.py::build_task_toml` to also write
  `SPEC_LIVE_CHECK_GATING = "true"` into `[verifier] env` (alongside
  `SPEC_LIVE_CHECK_ENABLED`); the generated `tests/test.sh` reads that var
  and folds `live_check.py`'s own JSON `.outcome` field (`"pass"` /
  `"fail_stale"` / `"not_verifiable"` — hand-authored `live_check.py`'s own
  contract, not schema-enforced) into `reward.txt` with AND semantics: the
  final reward is 1.0 iff the static tiers already say 1.0 AND `.outcome`
  is `"pass"` — both `"fail_stale"` and `"not_verifiable"` downgrade to 0.0,
  fail-closed (an unverifiable claim must never silently earn reward).
  `gating: true` is set by more than one spec today (it travels with
  `live_check.enabled`, and every live-checked scenario in the corpus gates
  on it) — the list is not enumerated here because it goes stale; the specs
  themselves are the register. Every spec that does NOT set it gains the same
  runtime branch as dead code (never entered, since `SPEC_LIVE_CHECK_GATING`
  is never set for them) — a strict no-op, same convention as `enabled`
  itself. The fixture-invoked shape (`--expect {ok,stale}`, called directly
  by `solution/solve.sh`/`solution/broken/*/solve.sh`) was, and remains, a
  SEPARATE, always-gating call shape independent of this flag — see that
  module's own docstring.

**Transient AWS failures.** A hand-authored `live_check.py` must run every
`aws` call through `tests/_live_lib.py`'s `run_aws`, which the generator emits
next to it in the same `tests/` directory and which is byte-identical in every
arm. It splits a failed call in two:

| class | examples | treatment |
| --- | --- | --- |
| TRANSIENT | client-side read/connect timeout, connection reset, `Throttling` / `ThrottlingException` / `RequestLimitExceeded` / `TooManyRequests` / `SlowDown`, `ServiceUnavailable` / `InternalError` / 5xx | retried with bounded exponential backoff plus jitter; raises `TransientExhausted` once the budget is spent |
| RESOLVED | `AccessDenied`, `ValidationException`, `NoSuchBucket`, `ResourceNotFoundException`, no credentials, no `aws` binary | returned to the caller unretried, mapped exactly as that oracle maps it today |

The budget is bounded three ways — at most `MAX_ATTEMPTS` attempts AND at most
`MAX_TOTAL_WALL_S` of wall clock per call, and at most
`MAX_PROCESS_RETRY_WALL_S` of RETRYING summed across every call one
`live_check.py` process makes, whichever binds first. The process-wide bound is
the one that matters: an oracle makes several sequential calls, so per-call
bounds alone would let a fat oracle outlive the 900s `[verifier]` timeout and
destroy the row instead of reporting it. Only retry cost is charged to it, so a
check that legitimately polls for minutes still gets its retries. Retrying a
RESOLVED failure is forbidden — it spends the verifier's clock re-collecting the
same answer — and no timeout marker may be broad enough to match a
harness-imposed deadline, which is a deterministic verdict. Enforced by
`generator/tests/test_live_lib.py`.

A `TransientExhausted` becomes `outcome: "not_verifiable"` with
`not_verifiable_kind: "transient-exhausted"`, and the generated `tests/test.sh`
**voids the row rather than scoring it**: for that kind and for `"api-error"` it
writes no `reward.txt` and exits 1, so harbor's `RewardFileNotFoundError`
reports the trial INVALID — the same contract as the `aws-unavailable` marker.
AWS never answered, so the row is neither a right nor a wrong solution, and a
regional throttle must not land in tokens-to-green as an agent failure. Every
other `not_verifiable` kind is a statement about the account and still gates to
0.0.

### 5.1 `verifier.idempotence` (optional, default disabled)

```yaml
verifier:
  live_check: { enabled: true, hand_authored: true, gating: true, … }
  idempotence:
    enabled: true      # default false
    gating: true       # default false; requires enabled
```

Added 2026-08-20 alongside §2.7 (`docs/design/poisoned-workspace-design.md` §5;
`DECISIONS.md` Amendment 28 §4). The question it answers is one no static tier
can: **after the agent's solution is green, does the agent's own toolchain
still report a pending change against what it just deployed?**

**It is a LIVE tier, and that is a blocking fact rather than a preference.**
`terraform plan -detailed-exitcode` returns `2` (changes present) for *any* plan
against empty state, and the generated static tier plans an empty working
directory — so a "second plan" is meaningless offline. Hence
`idempotence.enabled: true` **requires** `live_check.enabled: true`
(`spec_model.Spec._idempotence_requires_live_check`): no apply ⇒ no state ⇒
nothing to be idempotent about.

**Per-arm commands are injected unconditionally by the generator**, never read
from a spec key — the same "cannot go missing because a spec author forgot a
YAML key" discipline `TERRACONSTRUCTS_BUILD_COMMAND` uses
(`gen.py::IDEMPOTENCE_COMMAND`):

| Arm | Command | Converged | Pending |
|---|---|---|---|
| `hcl_raw` | `terraform plan -input=false -refresh=false -detailed-exitcode` | exit 0 | exit 2 |
| `terraconstructs` | `npx cdktn synth`, then a **post-synth re-probe of `terraform.tfstate`** (see below), then the same plan inside `cdktf.out/stacks/<id>/` (`<id>` = `workspace_id`, §0.1) | exit 0 | exit 2 |
| `awscdk` | `npx cdk diff --fail --no-lookups ScenarioStack` | exit 0 | exit 1 |

`cdk diff --fail` is the honest analogue for CloudFormation: "the toolchain's own
converged-state check reports no pending change against what is actually
deployed". A second synth + template self-diff is **not** an analogue — CDK
synth is deterministic, so that check is vacuous by construction and would
silently hand the awscdk arm a free pass.

`-refresh=false` on the TF arms for the same reason `build_toolchain_steps`
already uses it on a post-apply working tree: a refreshing plan re-contacts
AWS, and at the credential-free host gates (`gates/aws_stub.py`, the only
credential-limited context left since DECISIONS.md Amendment 32) that 403s on
anything beyond the two operations the stub answers, which would report
`pending_changes` for a reason unrelated to convergence.

**Three outcomes, mirroring `live_check`'s own contract**, written to
`/logs/verifier/idempotence-result.json` (plus the raw command output in
`/logs/verifier/idempotence.log`) whether gating or not:

- `converged` — exit 0;
- `pending_changes` — the arm's pending exit code;
- `not_verifiable` — anything else, **including the never-deployed case**
  (offline, or an agent that never applied). This case is caught by a
  **different mechanism per arm**, because the arms keep their converged state
  in different places, and getting it wrong would fake a `pending_changes`
  verdict for a run that never reached AWS:

  - **`hcl_raw` / `terraconstructs` — pre-flight file probe.** Before running
    anything the block probes for the arm's local state file; absent ⇒
    `not_verifiable` with a reason, and no plan is run at all. Needed because
    an offline `terraform plan` with no state is *always* exit `2` — the same
    code as a genuine pending change. The paths are
    `/app/project/terraform.tfstate` on `hcl_raw` (Terraform's implicit local
    backend) and `/app/project/terraform.<workspace_id>.tfstate` on
    `terraconstructs` — **not** `cdktf.out/stacks/<id>/terraform.tfstate`, see
    the correction below.
  - **`awscdk` — post-flight completion marker.** This arm keeps no local state
    (`cdk diff` reads the deployed CFN stack), so no local file can answer the
    question and a pre-flight probe is impossible. Instead, exit `1` is believed
    as `pending_changes` **only if** `idempotence.log` also contains
    `Number of stacks with differences:`. Needed because `cdk diff --fail`
    exits `1` both for "the diff found changes" and for "the CLI failed before
    diffing anything". MEASURED on this arm's exact pin (`aws-cdk 2.1135.0`,
    no range) with credentials unresolvable: exit `1`,
    `no credentials have been configured`, and **no marker** — and dropping
    `--fail` gives the same exit `1`, so a `--fail`-less pre-flight does not
    discriminate either. `cdk-toolkit.js` prints that marker unconditionally on
    the line before `return diffs && options.fail ? 1 : 0`, so it is present on
    every *completed* diff and absent on every early error exit.

  - **`terraconstructs` — plus a POST-SYNTH re-probe** (added 2026-08-20, task
    #15 round 3, from a verifier note; **path CORRECTED 2026-08-25**). The
    re-probe was written believing this arm's state lived at
    `cdktf.out/stacks/<id>/terraform.tfstate` — i.e. *inside* the directory
    `npx cdktn synth` rewrites — so a synth that cleaned that directory would
    leave the plan with **no state**, exit `2`, and be recorded as a genuine
    `pending_changes` verdict: precisely the fake verdict the pre-flight probe
    exists to prevent, delivered through the one window it cannot see through.
    The state file is therefore re-checked **inside** the command, after synth
    and before terraform is believed; a vanished state prints
    `IDEMPOTENCE_STATE_VANISHED:` and exits the reserved rc `9`
    (`gen.py::IDEMPOTENCE_STATE_VANISHED_RC`, distinct from every code
    terraform and cdk produce), which the generated block maps to
    `not_verifiable` with that reason.

    **The premise was wrong, and the correction matters more than the
    mechanism.** cdktn's `TerraformStack` installs a `LocalBackend` for any
    stack declaring no backend of its own
    (`packages/cdktn/src/terraform-stack.ts:340-341`), and that backend's
    default path is ``path.join(process.cwd(), `terraform.${stackId}.tfstate`)``
    (`packages/cdktn/src/backends/local-backend.ts:23`) — an **absolute** path
    baked into `cdk.tf.json` at synth time, corroborated by a real synthesized
    `cdk.tf.json` in this repo's own jobs directory
    (`{"backend": {"local": {"path": "/app/project/terraform.hello-version-api.tfstate"}}}`).
    So state lands at `/app/project/terraform.<workspace_id>.tfstate`, **not**
    under `cdktf.out/`, and the published probe path was simply never right —
    which is the whole of the `not_verifiable` verdict both live
    `named-resource-replacement` runs returned on this arm *despite* an apply
    AWS itself confirmed. The probe is fixed; the re-probe is repointed at the
    absolute path and is now expected **never to fire**, retained because the
    guarantee is the contract and the mechanism is cheap. The path holds
    regardless of credentials (`LocalBackend` is installed by `cdktn synth`
    unconditionally, independent of what answers `providerConfig` — and since
    DECISIONS.md Amendment 32 there is only one credential mode, live, so the
    question does not even arise), which is also what makes §2.7.1's
    cross-arm seed handoff work.

  - **Every arm, on a `workspace_seed.deploy` spec — the SEED MOVEMENT GUARD**
    (added 2026-08-25 with §2.7.1, finding H). The pre-flight probe above asks
    "did anything get applied?" by looking for state — and on a brownfield spec
    the *harness* wrote that state before the agent's first token, so the probe
    can no longer fire and a do-nothing agent would inherit the seed's own
    convergence as a `converged` verdict. The question therefore changes from
    "is there state?" to "did the state MOVE?": `pre_invoke.sh` stamps the
    seed's state identity into `/logs/seed-deploy-receipt.json`
    (`lineage`+`serial` on the two Terraform-shaped arms, `StackId`+
    `LastUpdatedTime` on `awscdk`), and the tier compares it against the
    identity now on disk. An unchanged identity, an absent receipt, a receipt
    carrying no identity, and unreadable state all yield `not_verifiable`.

    Two limits the reason strings state rather than paper over. **The guard
    proves only that the identity did not move, never that the agent applied
    nothing** — an apply that dies partway (this scenario's own trap: a rename
    forced to destroy-then-create, killed by `DependencyViolation`) did real
    work and still moved no serial. Both land on `not_verifiable`, which is the
    honest verdict for both. And on `awscdk` the identity comes from a live
    `describe-stacks`, so an unanswered question is **not** evidence about the
    account; the guard abstains rather than convicting, and says so on stderr
    (`SEED MOVEMENT GUARD ABSTAINED`) so a silent abstention cannot be mistaken
    for a check that ran and passed. The completion-marker guard above still
    covers that case.

  All mechanisms deliver the same guarantee, and it is the guarantee, not the
  mechanism, that is the contract: **with nothing deployed to check, this
  tier is skipped with a reason, never fake-passed, on all three arms.** See
  `gen.py::IDEMPOTENCE_STATE_PROBE` / `IDEMPOTENCE_COMPLETION_MARKER`
  (the empty string in either map means "this arm uses the other mechanism").

**`gating: true` is fail-closed and AND-composed** with `live_check.gating`, byte
for byte the same contract: final reward is 1.0 iff the static tiers say 1.0 AND
the live check's `.outcome` is `"pass"` AND this tier's outcome is `"converged"`.
Both `pending_changes` and `not_verifiable` downgrade to 0.0.

**Emission is generation-conditional, not a runtime-gated branch.** Unlike
`live_check`'s gating (a dead runtime branch every task carries), the idempotence
tier is declared in `tests/verify.py` **only** for a spec that opts in — an
always-emitted block would move every existing task's bytes. Verified: with
`idempotence` disabled, every pre-existing task's verifier is byte-identical.

Multi-step composition: the block rides the **final** step's `[steps.verifier] env`
only. An intermediate step is expected to leave pending changes (the next step is
what applies them), and gating it there would abort every trial at the
`min_reward` gate.

### 5.2 `verifier.teardown` (optional, default disabled)

```yaml
verifier:
  live_check: { enabled: true, hand_authored: true, gating: true, … }
  teardown:
    enabled: true      # default false
    gating: true       # default false; requires enabled
```

Added 2026-09-10 (`docs/design/batch-a-greenfield-blueprints.md` §12 (c);
`DECISIONS.md` Amendment 37, the teardown tier). A deliberate near-clone of §5.1
above, reusing that tier's machinery rather than inventing a second pattern. The
question it answers is one no static tier can: **when the agent's own toolchain
is asked to destroy what it deployed, does the destroy succeed?**

A static tier can see `force_delete = true` in the configuration, but the
argument is only a *proxy* for the requirement. The requirement is "teardown
leaves the account clean", and the only honest oracle for it is running the
agent's own teardown.

**IT GRADES THE AGENT'S TEARDOWN; IT IS NOT A CLEANUP MECHANISM.** aws-bench's
own post-trial reset is still what guarantees the account returns to baseline
(Amendments 17/18, re-proven in `docs/teardown-experiment-results.md`), and it
runs afterwards whatever this tier reports — so a `destroy_failed` verdict leaks
nothing. This sentence is the contract, not a note: an "improvement" that turned
the tier into the cleanup path would delete the reset's independent guarantee.

**It is a LIVE tier**, for §5.1's reason in a sharper form: with no apply there
is nothing to destroy, and an offline destroy of an empty working directory
exits 0 having removed nothing — i.e. it would report `clean` for a trial that
deployed nothing at all. Hence `teardown.enabled: true` **requires**
`live_check.enabled: true` (`spec_model.Spec._teardown_requires_live_check`).

**Per-arm destroy commands are injected unconditionally by the generator**,
never read from a spec key — the same "cannot go missing because a spec author
forgot a YAML key" discipline `IDEMPOTENCE_COMMAND` uses
(`gen.py::TEARDOWN_COMMAND`):

| Arm | Command | Clean | Failed |
|---|---|---|---|
| `hcl_raw` | `terraform destroy -input=false -auto-approve` | exit 0 | non-zero |
| `terraconstructs` | `npx cdktn synth`, the **post-synth state re-probe** (reserved rc `9`, §5.1), then the same destroy inside `cdktf.out/stacks/<workspace_id>/` | exit 0 | non-zero |
| `awscdk` | `npx cdk destroy --force ScenarioStack` | exit 0 **and** the completion marker | non-zero |

**A destroy that fails for a transient AWS reason is NOT retried by this tier.**
Amendment 35's bounded retry wraps `tests/_live_lib.py::run_aws`, i.e. individual
`aws` calls a hand-authored live check makes; the destroy is a *toolchain run*,
and the retry does not reach inside it. A transient failure therefore records
`destroy_failed` and, under `gating`, costs the trial its reward.

**Three outcomes**, written to `/logs/verifier/teardown-result.json` (plus the
raw command output in `/logs/verifier/teardown.log`) **whether gating or not**:

- `clean` — the destroy succeeded;
- `destroy_failed` — the destroy ran and did not;
- `not_verifiable` — nothing was deployed, or the command never reached AWS.
  Detected by the **same per-arm mechanisms §5.1 already defines**
  (`gen.py::TEARDOWN_STATE_PROBE` *is* `IDEMPOTENCE_STATE_PROBE`; one map, so
  the two tiers cannot come to disagree about where an arm keeps its state):

  - **`hcl_raw` / `terraconstructs` — pre-flight file probe.** State absent ⇒
    `not_verifiable` with a reason, and **no destroy is attempted**.
  - **`terraconstructs` — plus the post-synth re-probe**, for §5.1's reason:
    the state is at `/app/project/terraform.<workspace_id>.tfstate`, not under
    `cdktf.out/`, and a synth that cleaned the stack directory would leave the
    destroy with no state to act on.
  - **`awscdk` — post-flight completion marker.** This arm keeps no local state
    (CloudFormation is the state), so exit 0 is believed as `clean` **only if**
    `teardown.log` also contains `ScenarioStack: destroyed`. Exit 0 *without*
    the marker is `not_verifiable`, never `clean`. Unlike §5.1's `cdk diff`
    marker, this line is **not yet measured against the arm's exact CLI pin** —
    which is why the tier ships non-gating and why a live `clean` on this arm is
    one of the promotion criteria in `DECISIONS.md` Amendment 37, the teardown
    tier. A wrong marker fails **safe**: it
    reports `not_verifiable` for a destroy that succeeded, and can never report
    `clean` for one that did not.

  - **Every arm, on a `workspace_seed.deploy` spec — the SEED MOVEMENT GUARD**
    (§2.7.1, finding H), emitted from the same `gen.py::build_seed_movement_guard`
    §5.1 uses, with this tier's own wording. It is not optional here: on a
    brownfield spec the pre-flight probe above is **dead by construction**
    (`pre_invoke.sh` writes that state before the agent's first token), so
    without the guard an agent that deployed nothing — or whose apply died
    partway — would have the *harness's* seed destroyed on its behalf and be
    recorded `clean`. An unchanged identity, an absent receipt, a receipt
    carrying no identity, and unreadable state all yield `not_verifiable` **with
    no destroy attempted**; on `awscdk` an unanswerable `describe-stacks` makes
    the guard abstain on stderr rather than convict, and the completion marker
    still covers that case.

  The guarantee is the guarantee, not the mechanism, and it is §5.1's in the
  same words: **with nothing deployed to destroy, this tier is skipped with a
  reason, never fake-passed, on all three arms.**

**Ordering is load-bearing.** The block runs **after** `live_check` and **after**
the idempotence block. Destroying first would invalidate both — the live check
would assert against a deleted account and the idempotence plan would run
against emptied state. Both tiers share one placeholder line in
`tiers.py::main`, teardown always second.

**`gating: true` is fail-closed and AND-composed**, byte for byte §5.1's
contract with one more conjunct: final reward is 1.0 iff the static tiers say
1.0 AND the live check's `.outcome` is `"pass"` AND (if enabled) idempotence is
`"converged"` AND this tier's outcome is `"clean"`. Both `destroy_failed` and
`not_verifiable` downgrade to 0.0.

**Emission is generation-conditional, not a runtime-gated branch** — §5.1's
regression guarantee, verified the same way: with `teardown` disabled, every
pre-existing task's verifier is byte-identical.

**A catch may name this tier** — `predicted_tier_caught: "teardown"` (§3) — only
where the tier is `enabled` AND `gating`, so the mistake it names actually costs
a trial its reward. The host gates cannot run a destroy, so such a fixture is
graded by the `"live"` rule: static reward `1.0` plus a mechanically-earned
`LIVE_ONLY_CONFIRMED_MARKER`, and `gates/grading_proof.py::teardown_tier_proof`
accepts that run as the arm's proof of gradeability (DECISIONS.md Amendment 41).

Multi-step composition: the block rides the **final** step's `[steps.verifier]
env` only, for a stronger reason than idempotence's — a destroy after an
intermediate step deletes the substrate the next step is about to change, so
every later step would grade an empty account.

### 5.3 `verifier.neighbours` (optional, default disabled)

```yaml
verifier:
  neighbours:
    enabled: true      # default false
    gating: false      # default false; requires enabled
    live_check_depends: false   # default false; requires enabled and a gating live check
    resources:
      - out_of_band: quote-archive-bucket        # a §2.8 resource, by id
      - id: quote-function-logs                  # or a resource the seed stack owns
        kind: log_group
        physical_name: /aws/lambda/quote-service
```

The question no other tier asks: **after the agent's turn, does everything the
agent was not asked to touch still exist, unchanged?** A destroyed or rewritten
neighbour is collateral damage the static tiers cannot see and the live check
does not look for.

**Neighbours are addressed by physical name, never by logical id**, so the
same declaration reads the same resource on every arm. An `out_of_band`
reference resolves to that resource's per-trial name. A seed-stack reference
names the physical resource the §2.7.1 seed deploys, and is accepted only on a
spec with `workspace_seed.deploy`. The kinds are §2.8's four. A seed-stack
neighbour has no declared contents, so only its recorded fingerprint is
compared.

**Fingerprint.** After creating the out-of-band resources, `pre_invoke.sh`
reads every neighbour and writes `/logs/neighbours-record.json`. That is the
seed receipt's location (§2.7.1), outside `/logs/pre_invoke`, which ScriptRunner
deletes before the agent phase. A neighbour that is absent, unlike its
declaration, or unreadable aborts `pre_invoke.sh` (`neighbours_absent` exit 2,
`neighbours_unverifiable` exit 3) before the agent starts.

**Survival.** `tests/verify.py` calls `tests/neighbours.py::main`, which runs
`tests/tiers.py::main` unchanged with teardown held back, then re-reads every
neighbour live, then runs teardown. Teardown last, because a destroy would
remove the seed-stack neighbours this tier reads. The verdict comes from the
live re-read alone. The record is first checked against the declaration
embedded in `tests/verify.py`: same resources, kinds and origins, names inside
their declared pattern, declared contents matching. A record that fails that
check is not used.

**Notification entries are matched by shape.** A watched entry survives when
the bucket holds an entry of its recorded shape (type, destination ARN, events,
prefix, suffix), whatever that entry's id: S3 gives an entry written back with
an empty or missing `Id` a generated one, and aws-cdk-lib's notification handler
writes other owners' entries back that way. The declared id stays the spec's
handle and the record's key. A survivor under another id is listed in the
neighbour's result entry as `id_changed: [{"id", "now_id"}]` and named in its
detail; it never fails the tier. One live entry stands in for one watched entry.

**Outcomes**, written to `/logs/verifier/neighbours-result.json` whether gating
or not:

- `pass` — every neighbour exists with the fingerprint recorded before the agent
  (a notification entry under a new id included, noted as above);
- `fail` — at least one was destroyed or changed (the per-neighbour entry lists
  the keys that moved);
- `not_verifiable` — at least one read went unanswered
  (`not_verifiable_kind`: `api-error`, or `transient-exhausted` when Amendment
  35's retry budget ran out). Outranks `fail`;
- `run_invalid` — no record, or one the declaration contradicts.

**`checks.json`** (Amendment 55) gets one entry per neighbour, named by its
`id`, with status `pass`, `fail` or `not_verifiable`. Then comes one `outcome`
entry carrying the outcome string and `gating`. Recording is guarded and never
moves the verdict. `gates/emit_result.py` copies them onto the row as
`tier_evidence.checks`.

**`gating: true`** AND-composes with the other tiers: reward stays 1.0 only if
the outcome is `pass`. `fail` and `not_verifiable` (api-error) write 0.0.
`run_invalid` and `transient-exhausted` void the trial, with no reward file,
because neither says anything about the agent. **`gating: false`** records
everything and never touches the reward.

**Per-step survival (multi-step specs, §2.6).** The record is taken once, by
the task-level `pre_invoke/` before step 1. Every step's verifier runs the tier
against it, with a declaration scoped to that step: the seeded resources plus
the notification entries step mutations add up to and including that step
(`appended_notifications`, §2.6 "Out-of-band mutations"). A step mutation adds
its entry's fingerprint to the record and nothing else, so the contract at step
N is "every seeded resource, and every entry the harness added before step N,
still holds what the record says". A step's `tests/` stays readable during the
next agent phase, so no declaration names an entry a later step adds. The tier
is non-gating there: the hard gate between steps (`min_reward`) would end the
trial on a neighbour verdict, and the scored outcome belongs to the final
step's own oracle. Its verdict is evidence on every step's row.

**A catch may not name this tier.** Its negative is generator-owned:
`solution/broken/neighbour-destroyed/solve.sh`, emitted for every opted-in
arm. With `LIVE=1` it deletes the first recorded neighbour
(`neighbours.py destroy-one`) and then runs the reference. The host
falsifiability gate cannot reach AWS, so it grades that fixture by the
live-family rule (static reward 1.0 plus the printed `LIVE_ONLY_CONFIRMED`
marker, `catch_tier: neighbours`), against the final step's oracle on a
multi-step spec. The emulator pre-flight runs it for real and expects `fail`
from the tier: reward 0.0 when gating, 1.0 when not; on a multi-step spec it
deletes at the final step and expects `pass` at every earlier one.
`live_check_depends: true` states that the gating live check itself exercises a
neighbour (it requires delivery to it), so the destroyed neighbour also fails
the live check and the pre-flight expects reward 0.0 even when the tier does not
gate. It is not part of the declaration digest. A catch whose mistake damages a
neighbour says so with `neighbours_outcome` (§3); every other fixture is
expected to leave the tier at `pass`.

**Comparability.** The declaration's sha256 is in `task.toml` as
`[metadata].neighbours_sha256` and folded into the equipping hash, so rows
under different account premises are never pooled.

Emission is generation-conditional. With the tier disabled, no
`neighbours.py`, `neighbours.json`, fixture, env key or config entry is written,
and every pre-existing task is byte-identical.

---

## 6. `provenance`

```yaml
provenance:
  author: <string>
  date: <YYYY-MM-DD>
  prereg_section_refs: [<string>, ...]
```

Free-form but non-empty. `prereg_section_refs` cites the specific
`iac-abstraction-benchmark-prereg.md` sections (and/or
`docs/iac-abstraction-aws-bench-plan.md` Phase 1 table rows) this scenario
implements — for the four real seed scenarios this is how Slice E's
oracle-equivalence CI report ties a generated task dir back to the
pre-registered design. For `specs/_toy/*.yaml`, state plainly that the fixture
is **not** a prereg scenario (see the toy spec's own entry).

---

## 7. Full annotated example

[`specs/_toy/toy-ssm-parameter.yaml`](_toy/toy-ssm-parameter.yaml) exercises
every field in this document at minimum cardinality (2 catches, one of each
optional-field shape populated at least once, `terraconstructs` enabled to
exercise the 3-arm generator path). It is deliberately boring — a create-only SSM parameter plus
a scoped-read IAM role — precisely so a generator bug shows up as "the
generator did something wrong" and not "the scenario was hard." **Never
register it as a benchmark scenario**: it has no `anti-L2` catch, its
`predicted_tier_caught` values are illustrative and explicitly not
provider-schema-verified (see the file's own header and Amendment 3's
"s3-lambda-log-retention catch is falsified by the pinned provider" lesson
for why that verification step matters and was deliberately skipped here).

---

## 8. Generated layout

```
tasks/<scenario-id>/
    awscdk/
        task.toml
        instruction.md
        environment/            # byte-copy of arms/awscdk/environment/, entry_file overwritten
            Dockerfile            # unmodified — see arms/awscdk build-context contract
            preflight.sh
            docker-compose.yaml   # `services:\n  main: {}`, same as upstream convention
            workspace/
                ...                # unmodified except lib/scenario-stack.ts (added/overwritten)
                                    # and bin/app.ts (import + instantiation rewritten once)
        tests/
            test.sh                # shim: harbor executes this path, so it exports the two
                                    # in-container paths and execs verify.py
            static_tiers.sh        # shim: `verify.py --static-only`, the static tiers alone —
                                    # what every hand-authored solve.sh ends with
            tiers.py               # the verifier's mechanism, byte-identical in every task
            verify.py              # this task's config: build step (awscdk: build_command;
                                    # terraconstructs: gen.py-injected `npx tsc -p tsconfig.json`)
                                    # -> synth_command ->
                                    # structural_asserts (tier "0") -> opa
                                    # (tier "1", oracles/rego-cfn/<id>/policy.rego — §4.5)
                                    # -> writes /logs/verifier/reward.txt
            live_check.py           # scaffolded stub iff verifier.live_check.module names it;
                                    # never called while live_check.enabled == false
        solution/
            solve.sh                # writes a known-good lib/scenario-stack.ts, then runs the
                                    # same static_tiers.sh the agent's trial would run
        pre_invoke/                # present iff instruction.placeholders has a pre_invoke_random
            pre_invoke.py            # entry — never for file-seeding, see §2.2
            pre_invoke.sh
    hcl-raw/
        ...                        # same shape; environment/ byte-copy of arms/hcl-raw/environment/,
                                    # entry_file (main.tf) seeded resource-blocks-only; provider.tf
                                    # (bootstrap, non-agent-owned; live AWS is the only mode --
                                    # DECISIONS.md Amendment 32) copied unmodified alongside it --
                                    # see §2.4, finding G1
    terraconstructs/               # present iff arms.terraconstructs.enabled == true
        ...                        # same shape; environment/ byte-copy of arms/terraconstructs/environment/,
                                    # entry_file (lib/scenario-stack.ts) seeded resource-logic-only;
                                    # main.ts (App/provider bootstrap, non-agent-owned) regenerated
                                    # alongside it every run -- see §2.4, finding G1

oracles/
    <scenario-id>/
        intent.md                  # oracle.intent, verbatim — the human-readable single source
                                    # of truth referenced by both policy bundles below
    rego/<scenario-id>/
        policy.rego                 # hand-authored from oracle.structural_asserts (tier "1") +
                                     # oracle.rego_hints; graded against hcl_raw's AND
                                     # terraconstructs' `terraform show -json` plan output
    rego-cfn/<scenario-id>/
        policy.rego                  # hand-authored from the same structural_asserts + cfn_guard_hints;
                                      # graded against awscdk's synthesized CFN template (§4.5).
                                      # NOT interchangeable with rego/<id>/policy.rego above: different
                                      # `input` document (CFN template vs plan JSON) — see §4.5
        bridge.rego                  # optional: rules for the bridge arm alone (§1, "The bridge arm")

specs/<scenario-id>.yaml            # the source; this file
```

### 8.1 A deliberate deviation from directory grouping some earlier notes implied

Earlier planning language (and this task's own brief) suggested one flat
`oracles/<scenario-id>/{intent.md, policy.rego}` directory per
scenario. That's **not** what this doc specifies, on purpose: Slice A already
scaffolded `oracles/rego/README.md` and `oracles/rego-cfn/README.md` as
top-level, oracle-type-first directories, each explicitly documented as "One
`.rego` bundle per scenario catch... populated in Slice D" for each. Moving the
policy files
under a scenario-first `oracles/<id>/` tree would silently contradict two
already-committed READMEs for no functional gain (the content addressed is
identical either way — this is purely a grouping choice). This schema keeps
both `policy.rego` bundles where Slice A already said they'd go
(`oracles/rego/<id>/`, `oracles/rego-cfn/<id>/`) and adds **only**
`oracles/<scenario-id>/intent.md` as new, scenario-first, shared-by-both-
policies content — satisfying the spirit of "one place to find everything
about this scenario's oracle" (the intent doc) without relocating what Slice
A already placed. Flagged here explicitly — see the response accompanying
this document for the same note; overrule by editing this section directly
if the flat grouping was actually intended.

### 8.2 Generation rules (what the generator must enforce, checklist)

1. `tasks/<id>/<arm>/` exists for `awscdk` and `hcl_raw` always; for
   `terraconstructs` iff `arms.terraconstructs.enabled == true`. A disabled
   `terraconstructs` produces **no directory at all**, not an empty/stub one
   — `arms/terraconstructs/README.md` §4's "excluded from this arm" scenarios
   (e.g. `sfn-jsonata`) must not appear under `tasks/sfn-jsonata/terraconstructs/`.
2. `instruction.md` is assembled per §2.1's template; the generator diffs the
   shared portion (everything before the language line) across all generated
   arms for the same scenario and fails if they differ post-placeholder-
   substitution — this is the mechanical parity check the plan promises,
   not a manual review step.
3. `environment/` is a **byte-copy** of the corresponding `arms/<arm>/environment/`
   directory, then `entry_file` (and, for `awscdk`, `bin/app.ts`) is
   overwritten. Every other file is untouched — no re-pinning versions, no
   editing the Dockerfile, at generation time. If an arm's toolchain pin needs
   to change, that happens in `arms/<arm>/` first (own PR/commit), and
   regenerating a scenario picks it up automatically on the next generator run.
4. `task.toml [metadata].id` (a UUID): if a `task.toml` already exists at the
   target path, **reuse its existing UUID**; only mint a fresh `uuid4` for a
   path that has never been generated before. Regenerating an existing
   scenario (e.g. after an instruction wording fix) must not spuriously
   change the task's identity.
5. `task.toml [scenario].scenario_id = "anchor"` for every v1 generated task
   (the only *aws-bench* scenario that exists — see the terminology note
   below; not to be confused with a *cdktn-bench* scenario, one `specs/*.yaml`
   spec/task family, of which there are many). `agent_role_name` defaults to
   `"QALocalInvocationApplicationRole"` (read-only) and `[concurrency] mode`
   defaults to `"read-only"` — correct for every scenario whose
   `verifier.live_check.enabled` is `false` (no generated task calls a
   mutating AWS API, which is what lets generated tasks run concurrently
   against the shared `anchor` scenario without a reset cycle). A spec may
   override both via `verifier.live_check.agent_role_name`/
   `.concurrency_mode` (§5, Slice G addition) — required for any scenario
   whose agent phase performs real AWS mutations (`apigw-redeploy` is the
   first: `agent_role_name = "QALocalInvocationApplicationAdmin"`,
   `mode = "mutating"` — see `docs/adding-scenarios.md` for the
   role-selection rule and the maintenance procedure for extending
   `QARolesStack`).

   > **Terminology note — "scenario" is overloaded.** An *aws-bench*
   > scenario is a deployed AWS environment bound to one member account
   > (its own `scenario.toml`, `deploy.sh`, region SCP, CFN exports,
   > baselines and reset) — `anchor` plus, at `shard_count > 1`, its
   > identical shards `anchor-1 … anchor-(N-1)`; every generated task binds
   > to exactly one of them via `scenario_id` (§8.3, "Which shard"). A
   > *cdktn-bench* scenario
   > is the sense used everywhere in `docs/adding-scenarios.md`: a
   > `specs/<id>.yaml` spec and the N arm tasks it generates. `anchor`
   > deploys almost nothing (one SSM parameter + two IAM roles) because it
   > exists only to satisfy aws-bench's requirement that every task have a
   > member account — cdktn-bench grades the workspace artifact a plan or
   > synth produces, not resources deployed into that account. See
   > `docs/adding-scenarios.md`'s own terminology note for more, and
   > `ROADMAP.md` M7 for when a second aws-bench scenario would become
   > necessary.
6. `pre_invoke/` is generated **iff** `instruction.placeholders` contains a
   `source: pre_invoke_random` entry — never for any other reason, in
   particular never to seed starter files into the agent's workspace (that
   happens at Docker-image-build time via `environment/`, per the CONTEXT
   constraint that starter files "ship in the arm's Docker image, not via
   S3" — the same reasoning extends to "not via pre_invoke" for a task
   without a workspace seed, since pre_invoke and the agent run in different
   containers and only share the `/logs/pre_invoke/placeholder.json` →
   `{{token}}` channel).
7. `oracles/<id>/intent.md` is `oracle.intent` verbatim (§8.1).
   `oracles/rego/<id>/policy.rego` and this spec's awscdk-side bundle
   (`oracles/rego-cfn/<id>/policy.rego` — §4.5) are hand-authored (not
   generated) from `oracle.structural_asserts` +
   `oracle.rego_hints`/`cfn_guard_hints` — the generator scaffolds an empty
   file with a header comment pointing back at the spec if one doesn't exist
   yet, but does not attempt to synthesize policy logic itself. Exactly **two**
   policy files are scaffolded per scenario: the unselected awscdk engine's
   bundle is not created, so a stub that no trial ever runs cannot accumulate
   in the tree. Flipping the field later leaves the previous engine's bundle
   behind as an orphan for a human to delete — the generator never removes
   hand-authored policy content.
8. `solution/solve.sh` per arm is hand-authored (like every `aws-bench-datasets`
   solution) to write a **known-good** `entry_file`, then invoke the same
   the verifier the real trial runs — this is what the build
   plan's Phase 2 exit criterion ("reference solutions score 1.0 in all
   cells") checks.
9. A spec declaring `steps` (§2.6) emits §8.3's layout instead of a root
   `instruction.md` + `tests/` oracle. Every other rule above is unchanged —
   in particular rule 3 (`environment/` is still a byte-copy; a step never
   gets its own workspace) and rule 4 (the `[metadata].id` UUID is still
   reused).

---

### 8.3 Multi-step generated layout (`steps:`, §2.6)

```
tasks/<scenario_id>/<scenario-id>-<arm>/
    task.toml                       # + [scenario] scenario_id — the SAME value as the
                                     #   parent directory above (see "Which shard" below)
                                     # + multi_step_reward_strategy = "final"
                                     # + [[steps]] (name, min_reward on non-final steps
                                     #   only, [steps.agent], [steps.verifier] incl. env)
                                     # + [pre_invoke] timeout_sec, iff any step declares one
                                     # + [metadata] scenario_title (the whole-arc title;
                                     #   [task] description carries workspace_title, §0.1)
    environment/                    # UNCHANGED — one workspace, shared by every step
    steps/
        01-<slug>/
            instruction.md          # this step's prompt (per arm)
            tests/                  # this step's oracle: ops.py, tier0.py, tiers.py,
                                     # verify.py (that step's assert projection) and the
                                     # two shims,
                                     # policy.{rego,guard}, live_check.py if live-checked,
                                     # neighbours.py + _live_lib.py iff verifier.neighbours,
                                     # step_guard.py iff this step declares receipts or
                                     # out-of-band mutations (then verify.py's entry)
            pre_invoke/pre_invoke.sh # iff the step declares pre_invoke (never on step 01)
            pre_invoke/{neighbours.py,_live_lib.py,mutations.json}
                                     # iff the step declares out_of_band_mutations
            solution/solve.sh        # reference solution for THIS step (non-final steps only)
        02-<slug>/
            instruction.md
            tests/
    tests/
        README.md                   # the ONLY file here — see below
    solution/                       # UNCHANGED, task-root: the whole-scenario reference
        solve.sh                     #   solution (= the FINAL step's reference) and every
        broken/<catch>/solve.sh      #   negative fixture, graded against the FINAL oracle
        broken/<catch>/steps/<name>/solve.sh  # optional: this fixture's own form of a
                                     #   NON-final step, used instead of that step's reference
    pre_invoke/                     # iff workspace_seed.deploy or verifier.neighbours:
                                     #   the task-level seed deploy and seeding, run once
                                     #   before step 01 (§2.7.1, §2.8)
    (no root instruction.md)
```

**Which shard (`<scenario_id>`) a task lands under — single-step and multi-step
alike.** An aws-bench scenario is bound to exactly one AWS member account, and
its admission gate serializes mutating trials per `scenario_id`, holding the
lock across the trial *and* its reset. `generator/shards.py` therefore assigns
each `(spec, arm)` task a shard, from the single count `N` in
`generator/shards.toml`:

* shard 0 is `anchor` — the pre-existing account, which keeps its `env setup`;
  shard *k* ≥ 1 is `anchor-k`, a name-rewritten copy of `scenarios/anchor`.
* **read-only** tasks (`[concurrency] mode = "read-only"`, the default) all run
  on shard 0: they co-run under the gate's reader-preferring lock, so extra
  accounts buy them nothing.
* **mutating** tasks are spread over shards `1..N-1`, offset per `spec.id`, so
  that one spec's arms never share a shard, and never wait on each other's
  ~8.5 min reset, while `N - 1` is at least the number of arms it runs.
* at `N = 1` every task is `anchor` and the layout is exactly the pre-shard one.

The emitted `[scenario] scenario_id` and the parent directory always name the
same shard: `aws-bench-datasets`' registry generator derives the scenario from
the path while aws-bench reads the field, so a disagreement binds the task to a
scenario that was never deployed. Changing `N` therefore requires `make gen-all`
as well as `make shards`, and `make check` fails while `tasks/` is stale for the
declared count. A task that changes shard carries its destructive-safe files
(§8.2 point 8) to the new shard — the generator moves them before deleting the
copy on the old one. See `DECISIONS.md` Amendment 33 and `ROADMAP.md` M7.

**No root `instruction.md`.** Harbor sets `Task.instruction = ""` whenever
`[[steps]]` is present, and `gates/equipping.py` folds `steps/*/instruction.md`
into the equipping hash *only in the absence of a root one*. A leftover root
`instruction.md` would silently revert the hash to the single-step key while
the agent never saw that text, so the generator **deletes** it rather than
tolerating it.

**The shared root `tests/` holds no oracle.** Harbor uploads it during **every**
step's verification and only empties `/tests` at the start of the **next**
step's verification — i.e. after that step's agent has already run
(`harbor/verifier/verifier.py::_resolve_tests`,
`harbor/trial/multi_step.py::_reset_shared_step_verifier_dirs`). Anything
step-specific placed there is readable inside a later step's agent phase. The
generator writes a single step-agnostic `README.md` saying so, and **hard-errors**
rather than deleting a hand-authored `live_check.py` it finds there — that is
answer-key material, and only the author can say which step owns it.

**Reference solutions.** The task-root `solution/` tree is unchanged and stays
the whole-scenario reference: `gates/oracle_falsifiability.py` runs it and every
`solution/broken/<catch>/` fixture against the **final** step's oracle, which
§2.6 guarantees is the full tier suite — so those rows prove byte-for-byte what
they proved before the decomposition. Each **non-final** step additionally gets
`steps/<name>/solution/solve.sh`, required to score 1.0 against its own subset
oracle; that is the new obligation the decomposition creates (an unsatisfiable
intermediate oracle would abort every trial at the `min_reward` gate before the
next prompt ever fired). The final step has no `steps/<name>/solution/` — its
reference is the task-root one.

**A fixture's own earlier steps.** A live trial reaches the final step through
whatever the agent deployed earlier, and some mistakes span steps: a trial that
omits apigw-redeploy's `triggers` omits them at step 01 too. Replayed after
step 01's reference instead, the omission becomes a change at step 02 and
behaves differently live (removing `triggers` forces a new deployment). Such a
fixture ships its own form of each earlier step it differs on, at
`solution/<alt>/steps/<name>/solve.sh` or
`solution/broken/<catch>/steps/<name>/solve.sh` (and the same under a
step-local fixture's directory). `<name>` must be a step before the one the
fixture is scored at. Every gate that replays the steps runs the form instead
of the step reference and requires it to score 1.0 under that step's oracle:
`gates/oracle_falsifiability.py` (each form against its step's tests),
`gates/preflight_emulator.py` (the deployed sequence) and
`gates/artifact_collector.py`'s fixture list. The form is hand-authored like
every `solution/**/solve.sh`, so the generator keeps it. The task-root
reference has no such form: its earlier steps are the step references, and a
`solution/steps/` directory would read as an alternate solution.

---

## 9. Open questions (for the human, not for an implementing agent to guess past)

These are flagged, not silently resolved, because each has a real decision
behind it that the schema above commits to one answer for — recorded here so
a reviewer can find and override any of them in one place.

1. **§8.1 directory grouping.** This schema keeps the two `policy.rego`
   bundles under `oracles/rego/<id>/` and `oracles/rego-cfn/<id>/` (matching Slice
   A's already-committed READMEs) and adds a new `oracles/<id>/intent.md`,
   rather than moving everything under one flat `oracles/<id>/` tree as an
   earlier note phrased it. No functional difference either way — purely a
   directory-grouping call. If the flat grouping was actually intended,
   override by editing §8/§8.1 and moving the two placeholder READMEs.
2. **`predicted_tier_caught.hcl` as "the TF-shaped arms as a group," with a
   `terraconstructs_override` escape hatch (§3).** This reads the user's
   two-key `{awscdk, hcl}` shape as intentionally collapsing `hcl_raw` and
   `terraconstructs` into one predicted tier by default (since they share one
   Rego oracle and, per §4.2, literally the same `tf_jsonpath` expressions),
   with the override existing only for the confirmed case where
   terraconstructs' own typed surface diverges. An alternative reading is
   that `hcl` was shorthand for `hcl_raw` specifically and terraconstructs
   should have always been a required third key. Either is implementable;
   this schema picked the collapsing reading because it matches how the
   oracle is actually structured (§4.2) and because Amendment 3's own
   terraconstructs research already found the divergent case exists and
   named it precisely (the log-retention enum) — the override exists to
   carry exactly that finding.
3. **`instruction.placeholders` scope.** v1's only real placeholder need
   (per the anchor scenario exporting nothing) is `literal` and occasionally
   `pre_invoke_random`. `scenario_export` is speced (§2.2) purely as
   forward-compat for a hypothetical future non-anchor scenario or the
   Phase 2 state track — no v1 spec should use it, and the generator does not
   validate it beyond syntax (it can't, per §2.2). Confirm this is
   acceptable scope now, rather than deferring the whole placeholder
   mechanism until it's actually needed.
4. **`live_check` never gates v1 reward, even where `enabled: true` (§5,
   now real as of `apigw-redeploy` / `DECISIONS.md` "Amendment 12", not
   just "some future spec").** This schema treats flipping
   `live_check.enabled` as strictly additive/observational — confirmed,
   not just proposed: `apigw-redeploy`'s `tests/test.sh`-invoked
   `live_check.py` run still never writes `/logs/verifier/reward.txt`
   (only `/logs/verifier/live_check-result.json`). The genuinely GATING use
   of the same module is a separate call shape entirely
   (`live_check.py --expect {ok,stale}`, invoked directly by
   `solution/solve.sh`/`solution/broken/*/solve.sh`, never by the generated
   `tests/test.sh`) — worth reviewing if a future spec wants the
   verifier-invoked path itself to gate reward, since that would be the
   "replace the static tiers as the reward source" reading this point
   originally flagged as unconfirmed, and still is.
