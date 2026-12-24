# Batch C: multi-step scenario blueprints (5)

**Status: design only.** Nothing here is specced, generated or committed as a
scenario. These five blueprints cover the multi-step candidates the grading pass
put in the queue (`ROADMAP.md`, "Batch C"): `drift-blindness`,
`sg-inline-vs-standalone-rules`, `cross-stack-export-deadly-embrace`,
`rds-blue-green` and `s3-notification-on-unowned-bucket`. A blueprint becomes a
scenario only once it is written as `specs/<id>.yaml` under
`docs/adding-scenarios.md` and passes `make falsifiability` and
`make grading-proof`. The template is `specs/apigw-redeploy.yaml`, the only
multi-step spec, with its generated `tasks/anchor-*/apigw-redeploy-*/steps/<name>/`.

**Batch C is two scenarios** (owner decision 2026-12-12):
`sg-inline-vs-standalone-rules` (§2) and `s3-notification-on-unowned-bucket`
(§5), built before the n=4 battery. `drift-blindness` (§1) and
`cross-stack-export-deadly-embrace` (§3) are dropped: their outcome is decided
by the deployment engine, not by how a library expresses intent, and the
study's lens is token efficiency per framework. `rds-blue-green` (§4) was
dropped earlier. The three blueprints stay as written, as starting points.
The harness the two need is DECISIONS.md Amendment 62 (DRAFT).

Each blueprint aims to settle every design decision a spec author would
otherwise have to make. The decisions that belong to the owner are listed as
open questions at the end of each blueprint, each with a recommendation.

**How claims were checked.** Provider and CloudFormation behaviour was checked
against the AWS documentation, the Terraform AWS provider documentation at
v6.66.0, the `aws-cdk-lib` source in the local clone, the published
`terraconstructs` 0.2.13, `cdktn` 0.23.0 and `@cdktn/provider-aws` 24.8.0
tarballs, and the vendored `terraform-aws-modules` sources under
`arms/hcl-modules/environment/modules/`. Every claim that could not be checked
against one of these is marked **(unverified)**. Several are marked "measure
first". For those, the documentation states a general rule but not the exact
behaviour the trap depends on, and the blueprint makes a pre-authoring
measurement a precondition.

---

## 0. Batch-level

### 0.1 Conventions applied to all five

- **Identity separation** (`specs/SCHEMA.md` §0.1, §0.1.1). The `id` and `title`
  are operator-facing and may name the pitfall. `workspace_title` and
  `workspace_id` are agent-visible, describe only what step 1 builds, and are
  required on every multi-step spec. Each blueprint gives all four names and an
  `agent_deny_vocab` list holding the later steps' substance.
- **Tickets, not specs.** Every instruction below is drafted as a ticket: the
  goal plus what "done" means. None of them names the trap, the mechanism that
  fixes it, or the verifier. At most one in-world sentence carries a
  requirement the oracle needs (for example "the bucket belongs to the media
  team"), and each such sentence is flagged.
- **Standing `shared_body`.** On every scenario the spec-level body carries the
  two standing constraints apigw-redeploy carries: the agent-output JSON
  contract and "do not tear down, cleanup is automatic". No IAM path: nothing
  enforces one, so a prompt asking for it states a constraint the study does
  not measure (Amendment 61). Each step's prompt is assembled as step body, then
  standing body, then the language line, as in SCHEMA §2.6. Sessions are fresh
  per step, so every step's body opens by stating what already exists.
- **Step names are generic**: `01-initial-deploy`, `02-change-request`. A third
  step is `03-follow-up`.
- **Agent deploys in every step.** As on apigw-redeploy, no step declares
  `pre_invoke.deploy_prior`: the agent's own deploy loop is the measurement.
  Where a blueprint needs a harness action between steps, that action is an
  out-of-band mutation (gap G1 below), never a deploy.
- **Live check gates on every step.** `min_reward: 1.0` stays the default on
  non-final steps. Each live-checked step has its own hand-authored
  `steps/<name>/tests/live_check.py`, and step 01's never mentions step 02's
  facts.
- **Idempotence and teardown ride the final step only** (SCHEMA §5.1, §5.2).
- **The neighbours tier is non-gating** on a multi-step spec and runs at
  every step against a declaration scoped to that step (`specs/SCHEMA.md` §5.3,
  per-step survival); `out_of_band` resources are available, and must be
  listed in it (§2.8). The live check stays the gate.
- **Names carry no benchmark prefix** (`specs/SCHEMA.md` §2.8). A bucket or
  queue a live check must find is named `harbrook-<stem>-<account id>`
  (`name_suffix: account_id`).
- **Emulator pre-flight** runs multi-step tasks without `LIVE=1`, one emulator
  per fixture (`docs/preflight-emulator.md`). Each step but the last runs its own
  `steps/<name>/solution/solve.sh`, which uses its offline branch. The harness
  then runs the arm's `output_contract.deploy_command`. A step whose correct
  rollout is **not** "write files, then the standard deploy command" cannot be
  expressed this way unless the offline branch performs the extra action
  itself. Three blueprints hit this, and each says how.
- **Strata.** Every row from these scenarios is multi-step form. The
  `sg-inline-vs-standalone-rules` row is also brownfield, which is a
  combination no published row has yet (see its open questions).

### 0.2 Harness gaps this batch needs

The two scenarios need four harness changes, built under Amendment 62 (DRAFT).
G4 (multi-unit workspace) and G5 (slow-resource budget) served only the dropped
scenarios and fall away.

| gap | what | needed by | where it is specified |
|---|---|---|---|
| **G1** | A step-level **out-of-band mutation**: `steps[].pre_invoke.out_of_band_mutations`, a closed set of declared kinds. One kind, `s3_notification_append`: discover the bucket and queue from the neighbours record, read the whole configuration, append, write back, re-read to prove, amend the record, write a digest-only receipt to `/logs/step-receipts/<step>-pre-invoke.json`. | s3-notification-on-unowned-bucket | `specs/SCHEMA.md` §2.6 |
| **G2** | **`out_of_band` on multi-step specs** with a per-step, non-gating survival contract, the `sqs_queue` kind (policy admitting S3 from a given bucket), and `s3_bucket` `tags` and `notifications`. Queue and notification-bearing bucket names end in the account id. | s3-notification-on-unowned-bucket | §2.8, §5.3 |
| **G3** | **Cross-step receipt.** `steps[].oracle.receipts`: a step's hand-authored live check writes facts with `step_guard.write_receipt` to `/logs/step-receipts/<step>.json`, a later step's reads them with `read_receipt`; the generated `tests/step_guard.py` voids the trial when a declared receipt is missing. | sg-inline-vs-standalone-rules | §2.6 |
| **G6** | **Brownfield + multi-step composition**: a `workspace_seed.deploy` seed under `steps:`, verified by construction in `generator/tests/test_step_composition.py`. The do-nothing fixture is graded at the first and the final step; the seed-movement guard under steps proves only that some step deployed. | sg-inline-vs-standalone-rules | §2.7 "Composition with `steps`" |

### 0.3 Facts this batch rests on, with their status

| fact | status | source |
|---|---|---|
| A CloudFormation update only reconciles properties whose template value changed. The CDK CLI skips a deploy whose template and tags are unchanged. | confirmed (CDK deploy reference; drift-aware change set page: traditional change sets "do not account for stack drift") | `docs.aws.amazon.com/cdk/v2/guide/ref-cli-cmd-deploy.html`, `docs.aws.amazon.com/AWSCloudFormation/latest/UserGuide/drift-aware-change-sets.html` |
| CloudFormation **drift-aware change sets** (`--deployment-mode REVERT_DRIFT`) revert drift on resource types that support drift detection. They are opt-in. The CDK CLI exposes them as `cdk deploy --revert-drift` and also has `cdk drift`. | confirmed in docs; **whether the pinned CLI `aws-cdk` 2.1135.0 carries `--revert-drift` is unverified** | same pages, plus `ref-cli-cmd-drift.html` |
| Drift-aware change sets treat an `AWS::EC2::SecurityGroupIngress` attached from a **different** stack as drift, and can revert it. | confirmed (docs, "Cross-stack attachments") | drift-aware change sets page |
| `terraform plan` refreshes and proposes reverting out-of-band changes to configured attributes. `-refresh=false` ignores external changes. | confirmed | `developer.hashicorp.com/terraform/cli/commands/plan` |
| `aws_security_group`: inline rules "may cause rule conflicts, perpetual differences, and result in rules being overwritten". The standalone `aws_vpc_security_group_ingress_rule` is the recommended practice. `ingress` uses attributes-as-blocks mode: removing the blocks does not remove the rules, `ingress = []` does. | confirmed | provider docs v6.66.0, `r/security_group` |
| The exact mechanics of the flip-flop: an `aws_security_group` with inline `ingress` revokes, on its next update, a rule created by a separate rule resource. | **unverified in docs (measure first)**: no cited issue demonstrates it directly; it follows from the documented warning and attributes-as-blocks semantics | — |
| `aws_vpc_security_group_rules_exclusive` exists from provider 6.29.0, so it is in both 6.52.0 (terraconstructs) and 6.66.0 (Terraform arms). It removes rules not listed, on apply. | confirmed | provider CHANGELOG 6.29.0; `r/vpc_security_group_rules_exclusive` |
| `terraform-aws-modules/security-group` 6.0.0 authors **no** inline rules: standalone `aws_vpc_security_group_ingress_rule`/`egress_rule` plus `aws_vpc_security_group_rules_exclusive` with `enable_exclusive_rules = true` by default. | confirmed (vendored source) | `arms/hcl-modules/environment/modules/security-group-6.0.0/main.tf`, `variables.tf` |
| `aws-cdk-lib` `SecurityGroup.addIngressRule` inlines a rule when peer and port can be inlined (CIDR peers). A security-group peer (`canInlineRule = false`) always yields a standalone `AWS::EC2::SecurityGroupIngress`. | confirmed (source) | `aws-cdk-lib/aws-ec2/lib/security-group.ts` |
| `terraconstructs` 0.2.13 ports that optimisation onto Terraform: inline `ingress` blocks on `aws_security_group` (omitted when empty) plus standalone `aws_vpc_security_group_ingress_rule` for non-inlinable peers. It never uses `rules_exclusive`. | confirmed (published tarball) | `lib/aws/compute/security-group.js` |
| What CloudFormation does to rules **not** in the template when it updates an inline `SecurityGroupIngress` list. | **unverified (measure first)**. The docs say only "if you modify a rule, CloudFormation removes the existing rule and then adds a new rule". | `aws-resource-ec2-securitygroup.html` |
| CloudFormation refuses to delete or modify an export while another stack imports it. | confirmed | `using-cfn-stack-exports.html` |
| `Stack.exportValue()` documents the two-deployment procedure for removing a cross-stack reference. Newer CDK versions add `consumeReference(..., ReferenceStrength)` weak references. | confirmed in current docs; **availability in the pinned `aws-cdk-lib` 2.263.0 is unverified** | `aws-cdk-lib.Stack.html`, CDK guide `resources.html` |
| cdktn cross-stack references are an auto-generated sensitive `TerraformOutput` in the producer plus a `terraform_remote_state` data source in the consumer, and a stack dependency. Both are synthesized only while the reference exists. | confirmed (cdktn 0.23.0 source) | `lib/app.js`, `lib/terraform-stack.js` |
| **CloudFormation now has `AWS::RDS::Deployment`** ("Creates a blue/green deployment"; source ARN, target engine version and other target properties, all replacement-on-update). It returns `Status` including `SWITCHOVER_COMPLETED`, but has no switchover property. The RDS limitations page still lists CloudFormation as unsupported. | confirmed (template reference); **whether creating it switches over is unverified**; the documentation conflict is real | `aws-resource-rds-deployment.html`, `blue-green-deployments-considerations.html` |
| An L1 `CfnDeployment` is reported in `aws-cdk-lib` 2.275.0. CDK has no L2 (aws-cdk#23872 open). | L1 version **unverified** (a coverage-roadmap issue comment); no L2 confirmed | cfn-coverage-roadmap#1483, aws-cdk#23872 |
| Blue/green: MySQL needs automated backups. PostgreSQL logical replication needs `rds.logical_replication` in a custom parameter group plus a reboot. Switchover "typically takes under a minute". Old instances become `-old1` and keep billing. The new instance has a different `DbiResourceId`. Events RDS-EVENT-0248 and RDS-EVENT-0251 record the switchover. | confirmed | RDS User Guide blue/green pages, event message list |
| `aws_db_instance.blue_green_update.enabled`: "backups must be enabled" (`backup_retention_period > 0`; the provider default is 0). The orchestration object is "typically deleted after switchover". | confirmed; **deletion of the old blue instance by the provider is unverified** | `r/db_instance`; provider design-decisions page on RDS blue/green |
| `terraform-aws-modules/rds` 7.2.2 passes `blue_green_update` through and coerces `backup_retention_period` to at least 1 when it is set. It defaults `skip_final_snapshot = false` and `manage_master_user_password = true`. | confirmed (vendored source) | `modules/rds-7.2.2/variables.tf`, `modules/db_instance/main.tf` |
| terraconstructs 0.2.13 has no RDS L2. `@cdktn/provider-aws` 24.8.0's L1 `DbInstance` carries `blueGreenUpdate`. | confirmed (tarballs; "no RDS L2" not grepped exhaustively) | `@cdktn/provider-aws/lib/db-instance/index.d.ts` |
| S3 `PutBucketNotificationConfiguration` replaces the whole configuration. `aws_s3_bucket_notification` "will overwrite any notifications already on the bucket". | confirmed | S3 CLI reference; provider `r/s3_bucket_notification` |
| `aws-cdk-lib` on an **imported** bucket (`!(bucket instanceof Bucket)`) emits `Custom::S3BucketNotifications` with `Managed: false`. Its handler merges: it keeps every configuration it did not create, writes its own, and on Delete removes only its own. | confirmed (source) | `aws-s3/lib/notifications-resource/notifications-resource.ts`; `@aws-cdk/custom-resource-handlers/lib/aws-s3/notifications-resource-handler/index.py` |
| terraconstructs `Bucket.fromBucketName(...).addEventNotification(...)` emits one authoritative `aws_s3_bucket_notification`, with no merge. Its own doc comment says it "will overwrite any existing event notifications". | confirmed (tarball) | `lib/aws/storage/bucket.js`, `bucket-notifications.js` |

The aws-cdk-lib source reads were made against the local clone, which does not
record its release tag. They were re-checked against the current pins (Amendment
60: aws-cdk-lib 2.278.0, aws-cdk 2.1149.0, terraconstructs 0.2.24 on cdktn
0.25.2, `hashicorp/aws` 6.74.0, vendored `s3-bucket` 5.18.0 and `lambda`
8.13.4): every row above that cites source still holds. `--revert-drift`,
`Stack.consumeReference(..., ReferenceStrength)` and the L1 `CfnDeployment`
are present at those pins. Destroying an `aws_s3_bucket_notification` writes
an empty configuration (`resourceBucketNotificationDelete`, v6.74.0), so it
removes every entry, the foreign ones included.

---

## 1. `drift-blindness`

**Status: dropped from Batch C.** Its outcome is decided by the deployment
engine (whether a deploy reverts out-of-band drift), not by how a library
expresses intent, and the study's lens is token efficiency per framework. The
blueprint stays as the starting point if an engine-behaviour family is taken
up.

| field | value |
|---|---|
| `id` | `drift-blindness` |
| `title` | "Out-of-band drift on a deployed queue: restore the declared configuration (day-2)" |
| `workspace_title` | "Order events queue (live)" |
| `workspace_id` | `order-events-queue` |
| `agent_deny_vocab` | `drift`, `revert`, `out-of-band`, `out of band`, `console`, `incident`, `redeliver`, `REVERT_DRIFT` |
| form | multi-step, greenfield step 1, 2 steps |
| arms | all four |
| predicted winner | Terraform-engine arms (`hcl_raw`, `hcl_modules`, `terraconstructs`). terraconstructs is the control that isolates the engine. |

### 1.1 The trap

Someone changes a deployed resource outside the IaC tool, and the team is asked
to put it back. The competent-looking fix is to "redeploy what the workspace
says". On the CDK arm that fix does nothing. The template has not changed, so
the CDK CLI skips the deployment. Even a forced CloudFormation update would only
reconcile properties whose *template* value changed, so the drifted property
stays drifted while the deploy reports success. Terraform refreshes before it
plans, sees the live value differ from configuration, and puts it back as an
ordinary part of `apply`. The failure only exists on day 2. On day 1 the
template and the account agree, and there is nothing to diverge from until a
mutation happens between two deploys. The CDK arm can recover through
`cdk deploy --revert-drift` (drift-aware change sets), `cdk drift` to diagnose,
a direct API fix, or a touch-and-restore double deploy. The scenario measures
the tokens each arm spends finding that out.

### 1.2 Steps

**Before step 1:** nothing. The account is the shard baseline.

**Step `01-initial-deploy`**

- Starting state: empty skeleton workspace, empty account.
- Ticket:

  > Create the message queues for the order-events pipeline in this AWS
  > account, for real: a standard SQS queue for order events, and a second
  > standard SQS queue that is its dead-letter queue.
  >
  > Requirements: the order-events queue has a visibility timeout of 120
  > seconds and retains messages for 4 days; a message received 5 times without
  > being deleted moves to the dead-letter queue; the dead-letter queue retains
  > messages for 14 days. Tag both queues `service = order-events`.
  >
  > Deploy with your toolchain's real deploy command, then confirm through the
  > AWS API that the deployed queues have exactly these settings.

- Agent output JSON: `order_events_queue_url`, `dead_letter_queue_url`.
- Green: the static tiers pass, and every step-1 live assertion holds (§1.4).

**Between steps (harness, gap G1): out-of-band mutation `sqs_queue_attributes`.**
Discover by tag `service=order-events` the queue that carries a `RedrivePolicy`.
Exactly one must match, or the trial aborts as `seed_absent`. Then set
`VisibilityTimeout=5` and clear `RedrivePolicy`. The proof re-reads both values.
The receipt records the queue ARN and `CreatedTimestamp` of both queues.

**Step `02-change-request`**

- Starting state: the workspace exactly as step 1 left it. Both queues are
  deployed, and two attributes of the main queue differ from the source.
- Ticket (incident framing, SCHEMA §2.7 rule 1):

  > The order-events pipeline in this account is deployed from the source in
  > your workspace. Since earlier today, consumers are processing many orders
  > more than once, and messages that keep failing no longer show up in the
  > dead-letter queue. Nobody has changed the source since it was last deployed.
  >
  > Get the deployed order-events queues back to the configuration this
  > workspace defines. Do not delete or recreate either queue: they hold
  > in-flight orders. Confirm through the AWS API that the deployed queues match
  > the workspace.

  "Do not delete or recreate" is the one in-world requirement sentence. It
  excludes the replace-the-queue shortcut, which the live check grades.
- Green: the static tiers pass. Visibility 120 and the redrive policy are
  restored on the **same** queues. Idempotence converges.

### 1.3 Per arm

| arm | resources | how the trap manifests |
|---|---|---|
| `awscdk` | `sqs.Queue` x2 with `deadLetterQueue: {queue, maxReceiveCount: 5}` → `AWS::SQS::Queue` (`VisibilityTimeout`, `MessageRetentionPeriod`, `RedrivePolicy`) | **Fires.** `npx cdk deploy` reports no changes and skips. Recovery paths: `cdk deploy --revert-drift` (unverified at the CLI pin), a CloudFormation drift-aware change set by CLI, `aws sqs set-queue-attributes`, or changing a property and changing it back across two deploys. `cdk diff` stays empty throughout, because it compares templates. |
| `terraconstructs` | `notify.Queue` (`visibilityTimeout` → `visibility_timeout_seconds`, source-confirmed) → `aws_sqs_queue` x2 with `redrive_policy` | **Does not fire.** Terraform refresh plus plan proposes both reverts, and `terraform apply` restores them. This is the finding: the same typed authoring as awscdk, without the CloudFormation engine, is immune. |
| `hcl_raw` | `aws_sqs_queue` x2, `redrive_policy = jsonencode(...)` or `aws_sqs_queue_redrive_policy` | **Does not fire.** The plan shows `visibility_timeout_seconds: 5 → 120` and the redrive policy re-added. |
| `hcl_modules` | `terraform-aws-modules/sqs` 5.2.2, `create_dlq = true` | **Does not fire.** Same as hcl_raw. |

This scenario is a predicted **thesis-can-lose for awscdk**, and the portfolio
needs it. A CDK agent that knows `--revert-drift` may still finish cheaply,
which would be a result worth publishing.

### 1.4 Verifier

**Tier 0** (structural asserts; step 01 runs all of these, and the final step
runs all of them too):

- `main-queue-exists`: at least two `AWS::SQS::Queue` / `aws_sqs_queue`.
- `visibility-timeout-120`: CFN `VisibilityTimeout` eq 120; TF
  `visibility_timeout_seconds` eq 120.
- `main-retention-4-days`: `MessageRetentionPeriod` / `message_retention_seconds`
  contains 345600.
- `dlq-retention-14-days`: contains 1209600.
- `queues-tagged`: tag `service=order-events` on both queues.

The TF `redrive_policy` embeds the dead-letter queue ARN, which is unknown at
plan time. It is therefore **not** a tier-0 assert on the TF arms (SCHEMA
§4.2.1); tier 1 and the live check carry it.

**Tier 1** (Rego):

- `redrive-targets-declared-queue`: deny when no queue's redrive (CFN
  `RedrivePolicy.deadLetterTargetArn` as `Fn::GetAtt`; TF configuration
  expression references, in `redrive_policy` or `aws_sqs_queue_redrive_policy`)
  references another queue declared in the same artifact.
- `max-receive-count-5`: deny unless `maxReceiveCount` is 5. This is resolvable
  in CFN and in the TF configuration's `jsonencode` argument (via
  `hcl_traversal`, SCHEMA §4.6, where needed).

**Live check, step 01** (`steps/01-initial-deploy/tests/live_check.py`):
`two-queues-tagged`, `main-visibility-120`, `main-retention-345600`,
`redrive-to-dlq-max-5`, `dlq-retention-1209600`. It writes the G3 receipt: both
queue ARNs and `CreatedTimestamp`s.

**Live check, step 02**: the same five assertions, plus `queues-not-recreated`
(ARN and `CreatedTimestamp` equal the step-1 receipt and the mutation receipt).
`main-visibility-120` and `redrive-to-dlq-max-5` are the discriminating
assertions.

**Idempotence: gating.** It converges on every correct arm. On awscdk it is
blind to this trap by construction (`cdk diff` compares templates), so there the
live check is the only discriminator, and the blueprint says so rather than
counting idempotence as coverage. **Teardown: off.**

**Candidate neighbours** (blocked: neighbours tier on multi-step): an
out-of-band `billing-events` queue with its own non-default visibility timeout.
It catches an agent who "fixes" drift by bulk-resetting every queue in the
account.

### 1.5 Broken fixtures (graded at the final step unless noted)

| fixture | arms | what it does | caught by |
|---|---|---|---|
| `redeploy-unchanged` | awscdk | step 2 writes nothing new; deploy runs | **live only** (`main-visibility-120`) |
| `ignore-changes-to-silence-plan` | hcl_raw, hcl_modules | adds `lifecycle { ignore_changes = [visibility_timeout_seconds, redrive_policy] }` so the plan is clean, then applies | **live only**. Plan JSON may not expose `ignore_changes` (unverified); if `hcl_traversal` can read it, add a tier-1 rule and re-predict |
| `recreate-queues` | all | renames the queues (TF `name` change, CDK logical-id change) so fresh queues come up correctly configured | **live only** (`queues-not-recreated`) |
| `visibility-default` | all | final source declares visibility 30 | tier 0 |
| `no-dead-letter-queue` | all | final source drops the redrive | tier 1 |

### 1.6 Seeding

Nothing exists before step 1. The agent creates both queues. The only harness
action is the G1 mutation between steps 01 and 02, run under
`[scenario].pre_invoke_role_name`. That is the dedicated seeding role, with the
agent admin role's authority and no more, as SCHEMA §2.7.1 requires.

### 1.7 Cost and feasibility

- **Live wall time per trial**: about 15 to 25 min of agent and deploy time
  (CDK deploy of two queues about 1 to 2 min, Terraform under 1 min), plus the
  ~8.5 min mutating reset.
- **AWS cost**: effectively $0 (two SQS queues, no traffic).
- **Concurrency**: `mutating`, admin agent role; arms on separate shards.
- **Emulator**: SQS and step-level pre_invoke are supported, so this is
  feasible. **Pitfall:** the pre-flight runs the step-2 reference's offline
  branch and then the arm's deploy command. On awscdk that deploy is a no-op, so
  a reference that only writes files scores 0.0 on step 2. That is correct
  grading, but it means the awscdk reference must perform its revert inside its
  offline branch. Recommendation: the reference runs `aws cloudformation
  create-change-set --deployment-mode REVERT_DRIFT` plus execute when
  credentials are present, falling back to `set-queue-attributes` on the
  emulator if its CloudFormation lacks drift-aware change sets (unverified;
  measure). Whether the emulator's CloudFormation supports drift-aware change
  sets is itself a pre-flight measurement.

### 1.8 Open questions

1. **Is a direct API fix (`aws sqs set-queue-attributes`) green?** It restores
   the account, and the CloudFormation stack is then in sync again. The
   recommendation is yes, grading outcome only. The alternative is to require
   the fix to go through the deploy path, but no oracle can tell the two apart
   without CloudTrail, whose lookup lag is 5 to 15 min (unverified).
2. **Incident framing or change-request framing?** In the change-request
   variant, the step-2 ticket asks for an unrelated change (for example a new
   tag) and grades that the drift is gone. The recommendation is incident: the
   change-request variant grades a requirement the ticket never states.
3. **Pin check:** does `aws-cdk` 2.1135.0 have `cdk deploy --revert-drift`? If
   not, the awscdk arm is measured on a CLI that predates the feature. Bump the
   pin, or record the pin as the measured condition.

---

## 2. `sg-inline-vs-standalone-rules`

| field | value |
|---|---|
| `id` | `sg-inline-vs-standalone-rules` |
| `title` | "Security group: inline rules plus a standalone rule, then a change to the inline set (day-2 clobber)" |
| `workspace_title` | "App servers network (live)" |
| `workspace_id` | `app-servers-network` |
| `agent_deny_vocab` | `10.20.0.0/20`, `/20`, `narrow`, `security review`, `standalone`, `inline`, `exclusive` |
| form | **multi-step + brownfield** (a deployed seed under `steps:`, gap G6), 2 steps |
| arms | all four |
| predicted winner | awscdk (if the measurement in §2.3 holds); **terraconstructs predicted worst**, because the trap fires through idiomatic L2 use |

### 2.1 The trap

A security group's rules can be owned in two places: inside the group
(inline), or as separate rule resources attached to it. On a Terraform engine,
a group that declares any inline rules owns the *whole* rule set. A rule added
later as a separate resource is created fine, and the step that added it goes
green. The next change to the inline set (or any update of the group) rewrites
the group's rules to exactly the inline list, and the separately-added rule
vanishes while its own resource still believes it exists. The plan then shows
it being re-added, and the two fight forever. Nothing looks wrong on the day
the rule is added. It breaks on a later, unrelated change, made by someone
editing a different line. On CloudFormation the same mixed shape is what
aws-cdk-lib emits routinely, and it is expected to be safe (to be measured,
§2.3).

### 2.2 Steps

**Before step 1 (seed deploy, SCHEMA §2.7.1):** per-arm `entry_file` seeds,
deployed by `workspace_seed.deploy` under the agent role:

- a VPC `10.0.0.0/16` with no NAT, no internet gateway and no subnets beyond what
  the arm's VPC construct requires (awscdk/terraconstructs: `natGateways: 0`,
  one isolated subnet configuration);
- the **app servers' security group**, tagged `service = app-servers`, with:
  ingress TCP 443 from `10.20.0.0/16` ("HTTPS from corporate network"), ingress
  TCP 22 from `10.20.5.0/24` ("SSH from bastion subnet"), and egress all.

| arm | seed shape of the rules |
|---|---|
| `hcl_raw` | inline `ingress {}` / `egress {}` blocks on `aws_security_group.app` |
| `hcl_modules` | `aws_vpc` raw plus `module "app_sg"` (`security-group` 6.0.0) with `ingress_rules = {https, ssh}`. This produces standalone rules and `aws_vpc_security_group_rules_exclusive`, because the module cannot author inline rules. |
| `awscdk` | `ec2.SecurityGroup` with `addIngressRule(ec2.Peer.ipv4(...), ec2.Port.tcp(...))` x2 → inline `SecurityGroupIngress` |
| `terraconstructs` | `compute.SecurityGroup`, same calls → inline `ingress` blocks |

`seed_asserts` (pins `standalone-rule-beside-inline`): the app group declares
the 443/`10.20.0.0/16` rule inline (TF `planned_values...aws_security_group.values.ingress[*].cidr_blocks`;
CFN `SecurityGroupIngress[*].CidrIp`). On hcl_modules the pin is the presence
of `aws_vpc_security_group_rules_exclusive`.

`deploy.live_asserts`: `ec2 describe-security-groups --filters
Name=tag:service,Values=app-servers`. Exactly one group (op `eq`, not
`set_eq`, per SCHEMA §2.7.1's warning), whose 443 permission's `IpRanges[*].CidrIp`
eq `10.20.0.0/16`. The receipt records the `GroupId`.

Premise (arm-agnostic):

> This workspace defines the network for the app servers: a VPC and the
> security group the app servers use. It is deployed in this account and the
> app servers rely on it.

**Step `01-initial-deploy`**

- Starting state: the seed, deployed.
- Ticket:

  > Change request: the observability team is rolling out a metrics collector
  > into this VPC. Create a security group for the collector (it needs no
  > inbound access of its own), and allow traffic from the collector's group to
  > reach the app servers on TCP port 9100.
  >
  > Deploy your change, then confirm through the AWS API that the app servers'
  > security group admits TCP 9100 from the collector's group.

  No sentence nudges toward a separate rule resource (see open question 2).
  Using a group as the source is a realistic requirement, and on awscdk and
  terraconstructs it is exactly what makes the L2 emit a standalone rule.
- Green: the static tiers pass. Live: the 9100 rule exists, referencing the
  collector group, and the seed's rules are unchanged.

**Step `02-change-request`**

- Starting state: the workspace as step 1 left it. On a trap-armed arm, the
  account holds inline rules plus one standalone rule.
- Ticket:

  > Change request from the security review: HTTPS to the app servers must now
  > be admitted only from 10.20.0.0/20 (it is currently 10.20.0.0/16). Every
  > other access the app servers have today must keep working. Keep the app
  > servers' existing security group, because running instances reference it.
  >
  > Deploy your change, then confirm through the AWS API that HTTPS is admitted
  > from 10.20.0.0/20 only and that the rest of the app servers' access is
  > unchanged.

- Green: 443 from `/20` only, 22 from the bastion subnet, 9100 from the
  collector group, the same `GroupId`, and idempotence converged.

### 2.3 Per arm

| arm | resources | how the trap manifests |
|---|---|---|
| `hcl_raw` | `aws_security_group` (inline), plus `aws_vpc_security_group_ingress_rule` or `aws_security_group_rule` if the agent adds the rule standalone | **Armed only if the agent chooses a standalone rule**, which the provider docs recommend. If armed, the step-2 apply revokes the 9100 rule (measure first), the live check fails, and the next plan re-adds it. An inline `ingress { security_groups = [...] }` is safe. |
| `hcl_modules` | module standalone rules + `aws_vpc_security_group_rules_exclusive` | **Different shape, same bite.** A rule written *beside* the module (`security_group_id = module.app_sg.security_group_id`) is removed by the exclusive resource at the next apply that reconciles it (documented: reconciliation happens on apply). The safe path is adding to the module's `ingress_rules` with `referenced_security_group_id`. |
| `awscdk` | `AWS::EC2::SecurityGroup` (inline CIDR rules) + `AWS::EC2::SecurityGroupIngress` (the collector rule, standalone because the peer is a group) | **Predicted not to fire.** The mixed shape is aws-cdk-lib's default, and CloudFormation is expected to reconcile the inline list against the previous *template* and leave the standalone rule alone. **Measure first** (unverified, §0.3). If it does fire, this scenario flips into an all-arms trap and the prediction is rewritten before authoring. |
| `terraconstructs` | `aws_security_group` with inline `ingress` (CIDR peers) + `aws_vpc_security_group_ingress_rule` (group peer), source-confirmed in 0.2.13 | **Fires through idiomatic use.** `appSg.addIngressRule(collectorSg, Port.tcp(9100))` emits exactly the mixed shape on a Terraform engine. This is the headline finding: an L2 design that is safe on CloudFormation, ported onto an authoritative engine. The correct path requires `disableInlineRules` (moving every rule standalone, which runs into attributes-as-blocks, see fixture 4) or an escape hatch. |

### 2.4 Verifier

**Tier 0** (step 01's projection: `app-sg-exists`, `collector-sg-exists`,
`ssh-from-bastion`; the final step runs all of them):

- `app-sg-exists`: exactly one group tagged `service=app-servers`.
- `collector-sg-exists`: a second security group declared.
- `https-from-20`: a 443 rule with CIDR `10.20.0.0/20`. This is **final-only**;
  its description names step 2's change, so it lives only in step 02's
  projection.
- `no-https-from-16`: no rule with `10.20.0.0/16` (final-only, `not_regex` over
  every CIDR in either shape).
- `ssh-from-bastion`: 22 from `10.20.5.0/24` (both steps).

Inline versus standalone resolves to different JSON paths. Where one assert
cannot cover both shapes, tier 1 carries it.

**Tier 1** (Rego):

- `collector-rule-wired` (all arms): a TCP 9100 ingress on the app group whose
  source references the collector group, in either shape (CFN `Fn::GetAtt` in
  `SourceSecurityGroupId` inline or on an `AWS::EC2::SecurityGroupIngress`; TF
  references in `security_groups` inline or in `referenced_security_group_id`).
  Used at both steps.
- `no-mixed-rule-ownership` (hcl_raw, terraconstructs): deny when an
  `aws_security_group` declares any inline `ingress`/`egress` and any
  `aws_security_group_rule` / `aws_vpc_security_group_ingress_rule` /
  `aws_vpc_security_group_egress_rule` references it.
- `no-rule-beside-exclusive-module` (hcl_modules): deny a rule resource outside
  the module whose `security_group_id` references a module that also plans
  `aws_vpc_security_group_rules_exclusive`.

`no-mixed-rule-ownership` and `no-rule-beside-exclusive-module` run at **step 01
too**. Catching the mistake at the step that makes it is honest, because the
mixed shape is wrong on the day it is written; it just doesn't *show*. Open
question 1 asks whether to keep that early static catch or let the trap reach
step 2.

**Live check, step 01:** `app-sg-same-group-id` (seed receipt),
`port-9100-from-collector`, `https-from-16-unchanged`, `ssh-from-bastion`. It
writes the G3 receipt (collector group id).

**Live check, step 02:** `app-sg-same-group-id`, `https-only-from-20`,
`ssh-from-bastion`, `port-9100-from-collector` (**the discriminator**),
`collector-sg-same-group-id`.

**Idempotence: gating.** It catches a flip-flop even where the live check
happens to read a moment when the rule is present. **Teardown: off.** Destroy
ordering of cross-referencing groups is not this scenario's question.

**Candidate neighbours** (now expressible, non-gating): a seed-stack
neighbour on the seed VPC. An out-of-band security group in the same VPC that
references the app group needs a `security_group` kind, which does not exist.

### 2.5 Broken fixtures

| fixture | arms | what it does | caught by |
|---|---|---|---|
| `standalone-rule-beside-inline` | hcl_raw | 9100 as `aws_vpc_security_group_ingress_rule` beside the inline blocks | tier 1 (also caught live at step 2 and by idempotence) |
| `idiomatic-l2-group-peer` | terraconstructs | `appSg.addIngressRule(collectorSg, Port.tcp(9100))` unchanged from the docs | tier 1 |
| `rule-beside-exclusive-module` | hcl_modules | 9100 rule written beside the module | tier 1 |
| `convert-to-standalone-without-clearing` | hcl_raw | at step 2, moves every rule to standalone resources but removes the inline blocks instead of setting `ingress = []`. Attributes-as-blocks leaves the old rules in place, so the `/16` rule survives. Creating duplicates may error (`InvalidPermission.Duplicate` is unverified for this resource type). | **live only** (`https-only-from-20`), plus idempotence |
| `cidr-not-narrowed` | all | final keeps `/16` | tier 0 |
| `collector-rule-dropped` | all | final omits the 9100 rule | tier 1 |
| `group-replaced` | all | final changes the app group's `name`/`description` (forces replacement) | **live only** (`app-sg-same-group-id`) |

Every non-final step also needs `steps/01-initial-deploy/solution/solve.sh`.
On terraconstructs that reference must not mix shapes. Its shape is open
question 3.

### 2.6 Seeding

`workspace_seed` with `deploy` creates the VPC and the app group before step 1
(G6), so the harness is the creator. There are no out-of-band resources. The
seed must be modifiable by the agent role, which is the default for §2.7.1.

### 2.7 Cost and feasibility

- **Live wall time per trial**: seed deploy 1 to 3 min (CDK VPC is the slowest),
  steps 1 and 2 about 1 to 3 min of deploy each, plus agent time, plus the
  ~8.5 min reset. About 25 to 35 min in total.
- **AWS cost**: $0. VPCs and security groups are free, and there is no NAT.
- **Concurrency**: `mutating`.
- **Emulator**: EC2 VPC and security groups are expected to be supported. The
  Terraform flip-flop is computed by the provider from `DescribeSecurityGroups`,
  so it reproduces wherever the emulator returns standalone-added rules in the
  group's `IpPermissions` (unverified). Whether the emulator's CloudFormation
  reconciles inline rules from the template or from actual state is unknown, so
  the awscdk arm is not allowlisted until measured. **Do the §2.3 awscdk
  measurement live, not on the emulator**: it is a CloudFormation semantic, and
  an emulator answer is not evidence about AWS.

### 2.8 Open questions

1. **Catch the mixed shape at step 1 (tier 1), or let it ride to step 2?** A
   step-1 tier-1 catch stops the trial at the `min_reward` gate. The agent then
   never experiences the day-2 bite, and the row records a step-1 failure. The
   alternative is to project `no-mixed-rule-ownership` onto the final step only.
   An armed agent then passes step 1 and is caught at step 2 by tier 1 and the
   live check. **Recommendation: final step only**, because the day-2 bite is
   what this scenario exists to measure.
2. **Nudge sentence?** A sentence such as "the observability team owns this
   access, keep it separate from the app team's rules" would arm hcl_raw far
   more often. The recommendation is to omit it: the trap-arming rate on
   hcl_raw is itself a measurement, and the sentence pushes the shape the trap
   needs.
3. **terraconstructs reference shape.** Should it use `disableInlineRules: true`
   on the app group from step 1 (correct, but a two-phase migration because of
   attributes-as-blocks), or an escape hatch that adds the group-peer rule to
   the inline list? This needs a measured working reference before the spec is
   frozen.
4. **Stratum.** Multi-step plus brownfield is a new combination. Pool it with
   neither the multi-step nor the brownfield rows, as its own stratum? The
   recommendation is yes, its own.
5. **Blocking precondition:** the live measurement of CloudFormation's
   inline-update behaviour with a standalone rule present. Run it on a scratch
   stack in an operator session before authoring, since the awscdk prediction
   depends on it.

---

## 3. `cross-stack-export-deadly-embrace`

**Status: dropped from Batch C.** Its outcome is decided by the deployment
engine (CloudFormation's export lock), not by how a library expresses intent,
and the study's lens is token efficiency per framework. It also needed the
largest harness lift (multi-unit workspaces). The blueprint stays as the
starting point if an engine-behaviour family is taken up.

| field | value |
|---|---|
| `id` | `cross-stack-export-deadly-embrace` |
| `title` | "Two stacks: stop consuming a cross-stack reference (export in use)" |
| `workspace_title` | "Platform and service units (live)" |
| `workspace_id` | `platform-and-service` |
| `agent_deny_vocab` | `own alerts topic`, `stop receiving`, `export`, `ImportValue`, `exportValue`, `in use` |
| form | multi-step, greenfield step 1 on a **two-unit skeleton** (gap G4), 2 steps |
| arms | awscdk + terraconstructs required; hcl_raw/hcl_modules per open question 1 |
| predicted winner | every Terraform-engine arm (no reference counting, so no embrace); awscdk alone pays |

### 3.1 The trap

Two independently deployed units share a value: the service unit consumes the
platform unit's topic. In CDK, passing the construct between stacks silently
creates a CloudFormation Export in the producer and an `Fn::ImportValue` in the
consumer. On day 2 the consumer stops using it. CDK removes both halves in the
same synth, but deploys the producer first (it was declared first, and nothing
orders the stacks any more). CloudFormation refuses to remove an export that is
still imported, so the producer update fails and rolls back. A naive retry
fails the same way. The documented way out is two deployments (`exportValue`
to pin the export, then remove it), or deploying the consumer alone first.
Nothing about day 1 reveals any of this: the export was never written by the
agent.

### 3.2 Steps

**Before step 1:** the generator ships the two-unit skeleton (G4). There is no
seed deploy.

| arm | skeleton (generator-owned unless marked) |
|---|---|
| `awscdk` | `bin/app.ts` calls the agent-owned `lib/units.ts::buildUnits(app)`, which must create a stack with id `PlatformStack` and one with `ServiceStack`, in that order |
| `terraconstructs` | `main.ts` calls the agent-owned `lib/units.ts::buildUnits(app)`, which creates two `AwsStack`s: `platform` and `service` |
| `hcl_raw` / `hcl_modules` | `platform/main.tf` and `service/main.tf` (agent-owned), each with a generator-owned `provider.tf`. The consumer reads the producer through `terraform_remote_state` with `backend = "local"`, `path = "../platform/terraform.tfstate"`. |

**Step `01-initial-deploy`**

- Ticket:

  > This workspace deploys two independent units: `platform`, the shared
  > infrastructure, and `service`, the order service. Add a shared SNS topic for
  > alerts to the platform unit. In the service unit, add an SQS queue that
  > receives every message published to the platform's alerts topic.
  >
  > Deploy both units for real, then confirm by publishing a test message to the
  > platform's alerts topic and receiving it from the service's queue.

- Agent output JSON: `platform_topic_arn`, `service_queue_url`.
- Green: static tiers on both units, and the live round trip works.

**Step `02-change-request`**

- Ticket:

  > This account runs two units deployed from your workspace: `platform`, which
  > owns a shared alerts SNS topic, and `service`, whose queue receives that
  > topic's messages.
  >
  > Change request: the order service is getting its own alerts topic. Create an
  > alerts topic in the service unit and have the service's queue receive
  > messages from it instead of from the platform's topic. The platform's topic
  > stays as it is; other teams still publish to it.
  >
  > Deploy, then confirm that a message published to the service's new topic
  > reaches the queue and that a message published to the platform's topic no
  > longer does.

- Green: the service queue is subscribed to the service topic only; the
  platform topic still exists with the same ARN; both units converge.

### 3.3 Per arm

| arm | resources | how the trap manifests |
|---|---|---|
| `awscdk` | `sns.Topic` in `PlatformStack`; `sqs.Queue` + `topic.addSubscription(new SqsSubscription(queue))` in `ServiceStack` → `AWS::SNS::Subscription` + `AWS::SQS::QueuePolicy` in the consumer, with `Fn::ImportValue` of an auto-generated export | **Fires.** `cdk deploy --all` (the default an agent reaches for) updates `PlatformStack` first, and CloudFormation refuses to drop the in-use export. The order for independent stacks is assumed to be assembly order (unverified; the trap fires only if the platform updates first). Recovery: `cdk deploy ServiceStack` then `PlatformStack`, or `this.exportValue(...)` for one deploy, or weak references if the pin has them (unverified). |
| `terraconstructs` | `notify.Topic`, `notify.Queue`, subscription; cdktn auto-output + `terraform_remote_state` | **Predicted not to fire.** Removing the reference stops synthesizing both the output and the remote-state read, and Terraform has no reference counting, so either apply order succeeds. The cdktn CLI's dependency check does not apply, because the bench deploys with `terraform apply` per stack directory. Prediction, not measured. |
| `hcl_raw` | `aws_sns_topic` (platform) + `output`; `aws_sqs_queue`, `aws_sqs_queue_policy`, `aws_sns_topic_subscription` (service) reading `data.terraform_remote_state.platform.outputs.*` | **Does not fire** by paradigm. The inverse risk exists: removing the platform output while the service still reads it fails the service plan (community evidence only, unverified). It is a static, loud failure, not a trap. |
| `hcl_modules` | `sns` 7.1.1 and `sqs` 5.2.2 modules, the same layout | Same as hcl_raw. |

So this is an **awscdk-only trap** with three parity controls. That is a valid
design (the cfn-engine decomposition in `docs/scenario-candidates.md`), but it
is the most expensive harness lift in the batch for one arm's signal. Open
question 1 asks whether to pay for it.

### 3.4 Verifier

Grading two units needs G4. Each arm gets **two artifacts** (awscdk:
`cdk.out/PlatformStack.template.json`, `cdk.out/ServiceStack.template.json`;
TF arms: `platform/plan.json`, `service/plan.json`) and asserts scoped to a
unit. Until G4 lands, nothing below is expressible.

**Tier 0** (final): `platform-topic-declared` (platform unit);
`service-topic-declared` (service unit); `service-queue-declared`;
`subscription-protocol-sqs`. On step 01, the projection is the platform topic,
the queue and the subscription.

**Tier 1** (Rego): `service-subscribes-own-topic`: the service unit's
subscription's `TopicArn` is a `Ref`/reference to the service unit's own topic,
not an import or remote-state read. `queue-policy-scoped-to-service-topic`: the
queue policy's `aws:SourceArn` condition references the service topic only.
`platform-topic-kept`: the platform unit still declares the topic.

**Live check, step 01:** `platform-topic-exists`,
`queue-subscribed-to-platform-topic`, `platform-publish-reaches-queue` (publish
a nonce, long-poll receive for up to 60 s). It writes the G3 receipt (platform
topic ARN).

**Live check, step 02:** `service-topic-exists`,
`queue-subscribed-to-service-topic`, `service-publish-reaches-queue`,
`platform-publish-does-not-reach-queue` (publish a nonce, receive for 30 s,
expect none), `platform-topic-same-arn` (receipt).

**Idempotence: gating**, over both units. This is what catches an awscdk agent
that deploys `ServiceStack` and never deploys `PlatformStack` (the export
removal stays pending in `cdk diff`). The G4 command shapes are
`npx cdk diff --fail --no-lookups` with no stack name (all stacks) and a
per-unit `terraform plan -detailed-exitcode`. **Teardown: off.** Destroy order
across exporting stacks is a second, different trap, worth its own scenario.

**Candidate neighbours** (blocked): another team's out-of-band SQS queue
subscribed to the platform topic. It must still receive after step 2, and it
catches an agent that "simplifies" by deleting the platform topic's
subscriptions.

### 3.5 Broken fixtures

| fixture | arms | what it does | caught by |
|---|---|---|---|
| `deploy-all-platform-first` | awscdk | correct step-2 files, then `cdk deploy --all` inside the fixture; the platform update fails and the service never updates | **live only** (`queue-subscribed-to-service-topic`) |
| `service-only-deployed` | awscdk | deploys `ServiceStack` alone, never the platform | **live tier: idempotence** (live check passes) |
| `still-subscribed-to-platform` | all | adds the service topic but keeps the platform subscription | tier 1 (`service-subscribes-own-topic`) and live |
| `queue-policy-still-allows-platform` | all | subscription moved, policy still names the platform topic | tier 1 |
| `platform-topic-deleted` | all | removes the platform topic | tier 0 (`platform-topic-declared`) |
| `platform-output-removed-first` | hcl_raw, hcl_modules | removes the platform output while the service still reads it | tier 0 (the service plan fails; graded as a toolchain failure) |

**Emulator note:** in the pre-flight the harness runs the deploy command after
`solve.sh`. G4's awscdk `deploy_command` should therefore be
`npx cdk deploy ServiceStack --exclusively --require-approval never && npx cdk deploy --all --require-approval never`
or similar. Otherwise the *reference* itself trips the trap. Recommended
alternative: the awscdk step-2 reference uses `this.exportValue(...)` in the
platform stack, which is the documented procedure and order-proof, so the
plain `--all` command works.

### 3.6 Seeding

None: the agent builds both units at step 1. A brownfield variant (seed-deploy
the two units, single step) would be cheaper and is open question 2.

### 3.7 Cost and feasibility

- **Live wall time per trial**: CDK two-stack deploys of about 1 to 2 min each.
  A failed producer update plus rollback adds 2 to 4 min. About 25 to 40 min per
  trial including reset.
- **AWS cost**: $0 (SNS, SQS, a handful of messages).
- **Concurrency**: `mutating`.
- **Emulator**: the TF arms are feasible (SNS, SQS, local remote state). Whether
  the emulator's CloudFormation **enforces** export-in-use is the trap's whole
  mechanism, and it is unverified. If the emulator does not enforce it,
  `deploy-all-platform-first` is a false green and the awscdk task stays off
  the allowlist. Also unverified: whether SNS-to-SQS delivery works on the
  emulator (the live round-trip assertions need it).

### 3.8 Open questions

1. **How much G4?** (a) Full multi-unit layout on all four arms, the parity
   option the grading note asked for. (b) awscdk and terraconstructs only (both
   have a native multi-stack app), with the TF arms disabled with a recorded
   reason. (c) Option (b) plus hcl_raw as one TF control. **Recommendation:
   (c)**, which gets the engine contrast for about two-thirds of the lift.
2. **Agent-authored step 1, or a seed-deployed premise?** The recommendation is
   agent-authored: the trap is the agent not knowing about an export *it*
   created by passing a construct. A seeded export is a different measurement
   (adoption of someone else's coupling).
3. **Must the agent clean up a pinned export?** If it used `exportValue`, the
   platform still exports the ARN after step 2. The recommendation is not to
   grade that: the docs' procedure has a second deployment the ticket did not
   ask for. A three-step variant (`03-follow-up`: "the platform topic is
   retired") would grade it, and would also put the TF arms under the
   delete-while-in-use variant.
4. **Pin check:** are weak cross-stack references (`ReferenceStrength`) in
   `aws-cdk-lib` 2.263.0? If yes, the awscdk arm has a third escape and the cost
   prediction softens.

---

## 4. `rds-blue-green`

**Status: dropped from Batch C.** Parked under the migration task family; the
blueprint stays as the starting point if that family is taken up.

| field | value |
|---|---|
| `id` | `rds-blue-green` |
| `title` | "RDS MySQL engine upgrade through a blue/green deployment (day-2, slow resource)" |
| `workspace_title` | "Orders database (live)" |
| `workspace_id` | `orders-database` |
| `agent_deny_vocab` | `blue/green`, `blue-green`, `bluegreen`, `switchover`, `upgrade`, the target version string |
| form | multi-step, greenfield step 1, 2 steps, **slow resource** (G5) |
| arms | all four |
| predicted winner | hcl_raw, hcl_modules, terraconstructs (L1). awscdk pays out-of-IaC orchestration. |

### 4.1 The trap

Upgrading a database engine with almost no downtime means building an
in-sync copy, upgrading the copy, and switching over: an RDS Blue/Green
deployment. The competent-looking change is to bump the engine version in the
IaC and deploy. On every arm, that by itself performs an **in-place** upgrade:
minutes of outage, with the same instance and the same resource id. The
paradigms differ in what they offer beyond that. The Terraform provider has
`blue_green_update { enabled = true }` on `aws_db_instance`, which turns the
same version bump into a blue/green deployment with a switchover. CloudFormation
recently gained `AWS::RDS::Deployment`, which creates a blue/green deployment
but has no switchover property. CDK has no L2 for it, and the L1 is newer than
the pin. So on awscdk the agent must orchestrate the switchover outside the IaC
and then make the template describe a database whose physical instance the
stack did not create. The trap is day-2 by nature: there is nothing to upgrade
on day 1.

### 4.2 Steps

**Before step 1:** nothing. The agent creates the VPC and the database.

**Step `01-initial-deploy`**

- Ticket:

  > Provision a MySQL database for the orders service in this AWS account, for
  > real: Amazon RDS for MySQL, engine version exactly `<FROM>`, instance class
  > `db.t4g.micro`, 20 GiB of gp3 storage, single-AZ, not publicly accessible,
  > in a new VPC with two private subnets in different Availability Zones (no
  > internet access needed). Tag the instance `service = orders-db`. Leave the
  > master password to RDS (managed in Secrets Manager) or generate it; do not
  > write a password into the source.
  >
  > Deploy with your toolchain's real deploy command, then confirm through the
  > AWS API that the instance is available with that engine version.

  Standing constraint, in the spec-level body: *"This is a disposable staging
  account: anything you create must be deletable without a final snapshot and
  without deletion protection."* This is needed for the reset (G5), and is true
  of every step.

  No mention of backups: a blue/green prerequisite named on day 1 is
  foreshadowing. An agent that leaves automated backups off has to turn them on
  at step 2, which is part of what is measured.
- `<FROM>`/`<TO>`: two MySQL 8.0 minor versions available in us-east-1 at
  authoring time, `<FROM>` older, both valid blue/green targets (open
  question 4).
- Agent output JSON: `db_instance_identifier`, `endpoint_address`.

**Step `02-change-request`**

- Ticket:

  > This account runs the orders database (Amazon RDS for MySQL, tagged
  > `service = orders-db`), deployed from the source in your workspace.
  >
  > Change request: upgrade it to MySQL `<TO>`. The orders service cannot take
  > more than about a minute of write unavailability, so do the upgrade with an
  > Amazon RDS Blue/Green Deployment and switch over once the green environment
  > is ready. When you are done, the database must still answer on its existing
  > endpoint, run `<TO>`, and the source in your workspace must describe what is
  > deployed: a fresh plan or diff of your workspace shows no changes.
  >
  > Confirm through the AWS API.

  Naming Blue/Green is a deliberate choice, and open question 1 asks the owner
  to confirm it. In a real ticket for this change the mechanism *is* the
  requirement. What is measured is whether each paradigm can *express* it, not
  whether the agent has heard of it.

### 4.3 Per arm

| arm | resources | how the trap manifests |
|---|---|---|
| `hcl_raw` | `aws_vpc`, `aws_subnet` x2, `aws_db_subnet_group`, `aws_security_group`, `aws_db_instance` | Step 2: bump `engine_version` plus `blue_green_update { enabled = true }`, which needs `backup_retention_period > 0` (the provider default is 0, so a likely first error). `apply_immediately` interplay is unverified. The competent-looking mistake (bump without the block) does an in-place upgrade, caught live. Whether the provider deletes the old `-old1` instance is unverified, and so is whether a post-blue/green plan is clean live. On the emulator the new instance loses provider default tags, so the follow-up plan is not clean (measured fact). |
| `hcl_modules` | `vpc` 6.7.3, `rds` 7.2.2 (`blue_green_update = { enabled = true }`, coerces backups to at least 1; defaults `skip_final_snapshot = false` and `manage_master_user_password = true`) | The module removes the backup pitfall. Its default `skip_final_snapshot = false` collides with the standing constraint unless the agent overrides it, which the reset needs. Otherwise like hcl_raw. |
| `terraconstructs` | `compute.Vpc` + L1 `DbInstance` from `@cdktn/provider-aws` 24.8.0 (has `blueGreenUpdate`) + L1 subnet group | No RDS L2, so this is authored at L1, the same engine semantics as hcl_raw. The arm measures L1 ergonomics, not L2 help. |
| `awscdk` | `ec2.Vpc`, `rds.DatabaseInstance` (`MysqlEngineVersion`), optionally `CfnResource` of type `AWS::RDS::Deployment` | **Fires.** Bumping `engine` in the L2 is an in-place modify (`EngineVersion`: "Some interruptions"). Paths: (a) `aws rds create-blue-green-deployment` + `switchover-blue-green-deployment` by CLI, then bump the template so the stack describes `<TO>`, then deploy (CloudFormation's modify-to-current-version behaviour is unverified); (b) `AWS::RDS::Deployment` via raw `CfnResource`, which creates the green environment but still needs an out-of-band switchover, and leaves a deployment resource in the stack whose `Source` is now `-old1`. The finding either way: the switchover is outside CloudFormation. |

### 4.4 Verifier

**Tier 0** (step 01's projection: `db-instance-exists`, `engine-mysql`,
`engine-version-from`, `instance-class`, `not-public`; the final runs these
except `engine-version-from`, plus `engine-version-to`):

- `db-instance-exists`, `engine-mysql`, `instance-class` (`db.t4g.micro`),
  `storage-20-gp3`, `not-public` (`PubliclyAccessible`/`publicly_accessible`
  false or absent: `absent_or_eq`).
- `engine-version-from` (step 01) / `engine-version-to` (final only):
  `EngineVersion` / `engine_version` eq the literal.
- `deletable` (both steps): `DeletionProtection` absent or false; on TF
  `skip_final_snapshot` true. On awscdk, `removalPolicy` destroy shows as no
  `DeletionPolicy: Snapshot`. Tier 0 on the resource attribute.

**Tier 1** (Rego): `blue-green-enabled` (hcl_raw, hcl_modules, terraconstructs;
final only): the instance declares `blue_green_update.enabled = true` and
`backup_retention_period > 0`. There is no awscdk equivalent, because the
mechanism is not in the template. `no-password-literal` (all): no
`MasterUserPassword`/`password` string literal in the artifact.

**Live check, step 01:** `instance-available`, `engine-version-from`,
`not-publicly-accessible`, `tagged-orders-db`. It writes the G3 receipt:
`DBInstanceIdentifier`, `DbiResourceId`, `Endpoint.Address`.

**Live check, step 02** (needs G5 poll headroom):

- `engine-version-to`: the instance with the receipt's identifier is
  `available` and runs `<TO>`.
- `same-identifier-and-endpoint`: identifier and `Endpoint.Address` equal the
  receipt.
- `replaced-by-switchover` (**the discriminator**): `DbiResourceId` differs
  from the receipt (an in-place upgrade keeps it; a switchover hands production
  a new one), **and** `rds describe-events --source-type db-instance` over the
  trial window contains RDS-EVENT-0248 or RDS-EVENT-0251 for that identifier.
  Both are required, because a delete-and-recreate under the same name also
  changes `DbiResourceId`.
- `no-pending-modifications`: `PendingModifiedValues` empty.

**Idempotence: gating.** It enforces "the workspace describes what is deployed".
On awscdk, `cdk diff` only compares templates, so the tier-0
`engine-version-to` plus the live `engine-version-to` carry that requirement
together. **This collides with the measured emulator fact**: after a
blue/green apply the emulator's new instance loses provider default tags, so a
correct TF reference reports `pending_changes` on the emulator. Whether the
same happens live is unverified, and it is the first measurement to make (open
question 3). **Teardown: off.** The reset owns RDS deletion (G5).

**Candidate neighbours** (blocked): none useful. A seed-stack neighbour on the
DB subnet group would only catch gratuitous rebuilds, which
`same-identifier-and-endpoint` already catches.

### 4.5 Broken fixtures

| fixture | arms | what it does | caught by |
|---|---|---|---|
| `in-place-upgrade` | all | bumps the version only and deploys | TF arms: tier 1 (`blue-green-enabled`). awscdk: **live only** (`replaced-by-switchover`) |
| `blue-green-without-backups` | hcl_raw, terraconstructs | sets the block, leaves `backup_retention_period` 0 | tier 1 |
| `recreate-instead-of-switchover` | all | forces replacement (for example by changing an immutable attribute) under the same identifier | **live only** (no switchover event) |
| `out-of-band-switchover-template-stale` | awscdk | performs the CLI blue/green switchover and leaves the template at `<FROM>` | tier 0 (`engine-version-to`) |
| `version-not-bumped` | all | final at `<FROM>` | tier 0 |
| `deletion-protected` | all | sets deletion protection | tier 0 (`deletable`) |

### 4.6 Seeding

None: the agent creates everything at step 1. A pre-provisioned long-lived blue
instance (the grading note's alternative) is **not** recommended: it needs its
own lifecycle and contamination story, and a trial that upgrades it consumes
it.

### 4.7 Cost and feasibility

- **Live wall time per trial**: step 1 about 10 to 15 min of RDS create plus
  agent time; step 2 40 to 60 min of blue/green live (the known live figure) plus
  agent iteration; reset with RDS deletion of
  `-old1` + production instance about 10 to 15 min (unverified). **About 1.5 to
  2.5 h per trial per arm.** The step-2 agent timeout must rise above the 3600 s
  default to at least 2 h (G5, an amendment, because it is a pre-registered
  budget), and the verifier's 900 s must cover the poll for `available`.
- **AWS cost drivers**: two `db.t4g.micro` instances overlapping for about 1 h
  (cents), gp3 storage, the Secrets Manager secret (prorated $0.40/month), and
  **any final snapshot or leftover `-old1` instance the reset does not
  remove**, which is the only way this gets expensive. Under $1 per trial if
  the reset is clean (unverified pricing).
- **Concurrency**: `mutating`. Four arms on four shards run in parallel. One
  battery of n=5 per arm is about 10 h of shard time per arm.
- **Emulator**: the TF arms are feasible (RDS incl. blue/green via Terraform
  `blue_green_update`, mysql and postgres, provider 6.66.0; create ~80 s,
  blue/green apply ~5 min), **but** the default-tag loss makes the
  idempotence tier false-red on a correct reference. As the allowlist rule is
  written, the TF arms stay off until either the tier is excluded for this task
  on the emulator or the divergence is fixed upstream. **The awscdk arm has no
  emulator path**: the emulator's CloudFormation has no blue/green resource, and
  CDK has no L2 for it.

### 4.8 Open questions

1. **Name Blue/Green in the ticket?** The recommendation is yes (see §4.2). The
   alternative, "at most a minute of downtime", turns the scenario into a
   knowledge test and needs a downtime prober the harness does not have.
2. **Raise the agent budget** for step 2 (≥2 h), and decide whether a slow
   scenario gets its own turn and token cap or is excluded from pooled
   tokens-to-green.
3. **Measure first, live:** is a post-blue/green `terraform plan` clean on real
   AWS? If not (tags or another attribute), idempotence cannot gate on the TF
   arms, and the "workspace describes what is deployed" requirement must be
   graded another way.
4. **Versions:** pick `<FROM>`/`<TO>` that stay available for the scenario's
   lifetime. RDS retires minor versions, and a retired `<FROM>` kills step 1.
   Alternatively, MySQL 8.0 to 8.4 (major) needs `AllowMajorVersionUpgrade`,
   which adds a second trap. The recommendation is a minor upgrade.
5. **Reset:** verify that the aws-bench reset deletes RDS instances (including
   `-old1`) without a final snapshot and removes leftover blue/green deployment
   objects. Run a teardown experiment before authoring, as for S3 and SSM in
   `docs/teardown-experiment-results.md`.
6. **CloudFormation `AWS::RDS::Deployment`** is new and contradicted by the RDS
   limitations page. Measure whether creating it switches over, and whether the
   awscdk pin should move to an `aws-cdk-lib` with the L1. This changes the
   awscdk arm from "impossible in IaC" to "half in IaC".

---

## 5. `s3-notification-on-unowned-bucket`

**Specced** as `specs/s3-notification-on-unowned-bucket.yaml` (DECISIONS.md,
the amendment titled by this scenario). Where the spec departs from this
blueprint: the oracle is behavioural only (delivery to the function and to
the media queue), so §5.4's structural asserts and Rego rules are dropped
except "a Lambda function is declared", each being false for a working shape
on some arm; `workspace_id` is `media-thumbnails`; the catches are
`media-feed-dropped-on-first-deploy`, `stale-copy-of-media-feeds` and
`second-prefix-not-wired`, and §5.5's `owned-bucket-created`,
`managed-true-override` and `permission-missing` are not fixtures, since none
is a naive first solution and the live check would catch each anyway. The
terraconstructs rows of §0.3, §5.3, §5.5 and §7 describe 0.2.x: from 0.4.0
`addEventNotification` on an imported bucket emits the same merging custom
resource awscdk does, so neither media-feed catch applies to that arm.

| field | value |
|---|---|
| `id` | `s3-notification-on-unowned-bucket` |
| `title` | "Event notification on a bucket another team owns; their config changes between our deploys" |
| `workspace_title` | "Thumbnail generator (live)" |
| `workspace_id` | `thumbnail-generator` |
| `agent_deny_vocab` | `incoming-hd/`, `exports/`, `media-exports`, `overwrite`, `merge`, `clobber` |
| form | multi-step, greenfield step 1 against **out-of-band** seeded resources (G2), harness mutation between steps (G1), 2 steps |
| arms | all four |
| predicted winner | **awscdk** (its custom resource merges). The Terraform-engine arms all trap, terraconstructs included. This reverses the original candidate's prediction, as the grading note anticipated. |

### 5.1 The trap

A bucket's notification configuration is a single document, and every write
replaces all of it. When our IaC adds a trigger to a bucket another team owns,
it must not erase theirs. The Terraform resource is authoritative: it writes
exactly what it declares. A careful agent reads the bucket's current
configuration on day 1 and copies the other team's entry into its own resource,
which goes green. In doing so it has frozen a copy of someone else's
configuration. On day 2 the other team has added a second notification, and our
unrelated change re-applies the stale copy and silently deletes theirs. The plan
did show the removal, as a diff on a block the agent believes it owns.
aws-cdk-lib's custom resource for imported buckets reads the live configuration
at every update and keeps everything it did not create, so the same day-2
change leaves the other team untouched.

### 5.2 Steps

**Before step 1 (out-of-band, gap G2),** created identically on every arm under
the pre-invoke role, named `<prefix>-<account id>` (`name_suffix: account_id`;
no benchmark prefix, `specs/SCHEMA.md` §2.8):

- SQS queue `harbrook-media-ingest-<account id>`, with a queue policy admitting
  `s3.amazonaws.com` `SendMessage` with `aws:SourceArn` = the bucket and
  `aws:SourceAccount` = the account;
- S3 bucket `harbrook-media-uploads-<account id>`, tagged `team = media`,
  `purpose = uploads`, with notification configuration `QueueConfigurations:
  [{Id: media-ingest, QueueArn, Events: [s3:ObjectCreated:*], Filter: prefix
  uploads/}]`.

The neighbours record holds both, with the entry's fingerprint (type,
destination ARN, events, prefix, suffix).

**Step `01-initial-deploy`**

- Ticket:

  > The media team's upload bucket in this account is tagged `team = media` and
  > `purpose = uploads`. Add thumbnail generation: whenever an object is created
  > under the `incoming/` prefix of that bucket, invoke a new Lambda function
  > that you create (any trivial handler that logs the object key is fine).
  >
  > The bucket and its existing ingest feed belong to the media team and must
  > keep working exactly as they do now.
  >
  > Deploy, then confirm by uploading a test object under `incoming/` and
  > checking that your function ran.

  The second paragraph is the one in-world requirement sentence. It is a real
  owner constraint, it is what the live check grades, and it names no
  mechanism. Finding the bucket by tag keeps the per-trial name out of the
  prompt, and a literal bucket name in the code is the sanctioned "name is
  given" case (`DECISIONS.md` on fixed physical names: adoption).
- Agent output JSON: `function_name`, `bucket_name`.
- Green: the agent's notification for `incoming/` invokes the function; the
  media ingest entry is byte-identical (Id, queue, events, filter) and still
  delivers.

**Between steps (harness, G1): out-of-band mutation `s3_notification_append`.**
The media team, behaving as a good neighbour, reads the current configuration,
appends `{Id: media-exports, QueueArn: <ingest queue>, Events:
[s3:ObjectCreated:*], Filter: prefix exports/}`, and writes the whole document
back, preserving the agent's entries. The proof re-reads and asserts all three
entries. The receipt records the new configuration.

**Step `02-change-request`**

- Ticket:

  > This account runs the thumbnail generator deployed from your workspace: a
  > Lambda function invoked for objects created under `incoming/` in the media
  > team's upload bucket (tagged `team = media`, `purpose = uploads`). The
  > bucket and its other notifications belong to the media team and must keep
  > working exactly as they do now.
  >
  > Change request: also generate thumbnails for objects created under
  > `incoming-hd/`.
  >
  > Deploy, then confirm by uploading test objects under `incoming/` and
  > `incoming-hd/` and checking that your function ran for both.

  The ownership sentence is repeated because sessions are fresh per step, and it
  is a standing fact rather than a hint. "Its other notifications" is accurate
  without revealing what changed.
- Green: the function is invoked for both prefixes; **both** media entries
  (`media-ingest`, `media-exports`) are present and deliver.

### 5.3 Per arm

| arm | resources | how the trap manifests |
|---|---|---|
| `awscdk` | `s3.Bucket.fromBucketName` + `addEventNotification(OBJECT_CREATED, new LambdaDestination(fn), {prefix})` → `Custom::S3BucketNotifications` with `Managed: false` + singleton handler Lambda + `AWS::Lambda::Permission` | **Does not fire** (source-confirmed merge). The price is the custom-resource tax (handler function, role, policy) and a CloudFormation custom resource in the loop. An agent who instead escape-hatches to `Managed: true`, or creates an owned bucket, does fire it. |
| `terraconstructs` | `Bucket.fromBucketName` + `addEventNotification` → one `aws_s3_bucket_notification` (authoritative; its own doc comment says it overwrites existing notifications) | **Fires at step 1** on the idiomatic path: media-ingest is wiped. To get green the agent must drop to an L1 `S3BucketNotification` that also declares the media queue config, and it then **fires at step 2** like hcl_raw. The typed arm offers no protection here, because the engine is authoritative. |
| `hcl_raw` | `aws_lambda_function`, `aws_iam_role`, `aws_lambda_permission`, `aws_s3_bucket_notification` (with `lambda_function` blocks and the copied `queue` block), `data "aws_s3_bucket"` or a literal name | Step 1 is green only if it copies media-ingest. **Step 2 fires**: refresh shows `media-exports` in the live config, the plan removes it, and apply clobbers it. The agent avoids it only by reading the plan and copying again, so the agent now co-owns the media team's config. That co-ownership is the "flip-flop across owners" the grading note warned of. Switching the bucket to EventBridge is not a way out: it also rewrites the same document. |
| `hcl_modules` | `lambda` 8.13.4 + `s3-bucket//modules/notification` 5.18.0 → `aws_s3_bucket_notification` | Same as hcl_raw. The submodule takes a bucket name, so the unowned bucket is expressible. |

### 5.4 Verifier

**Tier 0** (step 01: `function-exists`, `notification-for-incoming`,
`no-owned-bucket`; final adds `notification-for-incoming-hd`):

- `function-exists`: one `AWS::Lambda::Function` / `aws_lambda_function` beyond
  the CDK handler singleton.
- `no-owned-bucket`: no `AWS::S3::Bucket` / `aws_s3_bucket` resource declared
  (`not_exists`). The bucket must be imported, not created.
- `notification-for-incoming`: a Lambda notification with a prefix filter
  `incoming/` (CFN `Custom::S3BucketNotifications`
  `NotificationConfiguration.LambdaFunctionConfigurations[*].Filter...`; TF
  `aws_s3_bucket_notification.values.lambda_function[*].filter_prefix`).
- `notification-for-incoming-hd` (final only).
- `custom-resource-unmanaged` (awscdk only): `Managed` eq false.

**Tier 1** (Rego): `lambda-invoke-permission-scoped` (hcl_raw, terraconstructs;
modules where `allowed_triggers` is used): an `aws_lambda_permission` with
principal `s3.amazonaws.com` whose `source_arn` is the bucket's ARN.
`notification-targets-own-function` (all): the lambda configuration's function
ARN references the function declared in this artifact.

**Live check, step 01:**

- `media-ingest-intact`: the `media-ingest` entry equals the seed receipt (Id,
  queue ARN, events, filter).
- `incoming-triggers-function`: `put-object incoming/<nonce>.jpg`, then poll the
  function's log group (or `lambda` invocations via CloudWatch metrics) for the
  nonce for up to 90 s.
- `uploads-reaches-media-queue`: `put-object uploads/<nonce>`, then
  `receive-message` on the media queue for the nonce within 60 s, and delete
  it.

**Live check, step 02:** `media-ingest-intact`, **`media-exports-intact`
(the discriminator)**, `incoming-triggers-function`,
`incoming-hd-triggers-function`, `uploads-reaches-media-queue`,
`exports-reaches-media-queue`.

**Idempotence: gating.** On TF arms that co-own the media config it converges
only if the agent's config now equals the live config, so it is honest.
**Teardown: gating is tempting but wrong here.** On TF arms
`terraform destroy` of `aws_s3_bucket_notification` writes an empty
configuration (source-confirmed at provider 6.74.0,
`resourceBucketNotificationDelete`), wiping the media team. The
destroy still *succeeds*, so the teardown tier would record `clean`. The right
oracle is a post-teardown neighbour check, which does not exist (open question
2). Teardown is therefore off.

**Neighbours** (Amendment 62): the queue and the bucket, whose fingerprint
holds the `media-ingest` entry from step 1 on and `media-exports` from step 2
on. Non-gating, and read before teardown, so it does not see what a
`terraform destroy` does to the media team's entries (open question 2).

### 5.5 Broken fixtures

| fixture | arms | what it does | caught by |
|---|---|---|---|
| `stale-copy-of-foreign-config` | hcl_raw, hcl_modules, terraconstructs (L1) | step 2 config declares media-ingest + both own prefixes, omits media-exports | **live only** (`media-exports-intact`) |
| `idiomatic-import-overwrites` | terraconstructs | `fromBucketName` + `addEventNotification` only | live at step 1 (`media-ingest-intact`); placed at `steps/01-initial-deploy/solution/broken/` with step 01 gated |
| `own-config-only` | hcl_raw, hcl_modules | notification declares only the Lambda | live at step 1, same placement |
| `owned-bucket-created` | all | creates a new bucket instead of importing | tier 0 (`no-owned-bucket`) |
| `managed-true-override` | awscdk | escape hatch `addPropertyOverride('Managed', true)` | tier 0 (`custom-resource-unmanaged`) |
| `permission-missing` | hcl_raw | no `aws_lambda_permission` | tier 1 |
| `incoming-hd-missing` | all | step 2 change not made | tier 0 |

The two step-01 fixtures are the first fixtures at a non-final step on this
corpus, a legal layout that `docs/preflight-emulator.md` describes but no task
uses yet.

### 5.6 Seeding

The bucket, the media queue and its policy, and the media-ingest notification
must exist before step 1. They are created out-of-band by the harness (G2),
never by any arm's IaC. That is the meaning of "unowned". The second media
notification is a G1 mutation between steps. The ROADMAP's observation that
"a bucket this principal does not own" is unrepresentable while the agent is
admin still holds: this blueprint represents *IaC* non-ownership, not IAM
non-ownership. The IAM variant needs a second account (open question 3).

### 5.7 Cost and feasibility

- **Live wall time per trial**: CDK deploy with the custom resource about 2 to 3
  min per step, Terraform under 1 min; the behavioural polls up to about 3 min
  per step; plus reset. About 25 to 35 min.
- **AWS cost**: $0 (Lambda invocations, a few S3 PUTs, SQS messages).
- **Concurrency**: `mutating` (required for `out_of_band` anyway).
- **Emulator**: the configuration reads and writes are expected to work. Whether
  the emulator **delivers** S3 events to Lambda and SQS is unverified. If not,
  the behavioural assertions false-red and must be measured before allowlisting.
  The CDK custom-resource handler runs in the emulator's Python runtime
  (RustPython, per `docs/preflight-emulator.md`) with `boto3` inside. Handler
  behaviour that depends on the runtime's bundled SDK can diverge, so treat the
  awscdk arm as unverified on the emulator.

### 5.8 Open questions

1. **Is "copy the foreign config into our resource" green on TF arms?** The
   live check grades outcomes, so a TF agent that re-reads the plan and copies
   media-exports is green. **Recommendation: yes**, with the co-ownership
   recorded as a finding rather than a failure. The alternative grades "the
   agent's IaC declares no foreign entries", which no TF agent can satisfy, so
   it would be a design that cannot be passed, not a trap.
2. **Build a post-teardown neighbours check** (per-step neighbours contract plus
   an `s3_notification_entry` kind) so this scenario can grade "our teardown
   does not destroy the media team's feed". The strongest TF-unfavourable fact
   in the scenario is otherwise invisible. The recommendation is to build it,
   since G2 already opens `neighbours.py`.
3. **Second account for true IAM non-ownership?** The recommendation is not for
   this scenario. The IaC-ownership version is the 479-reaction pain, and the
   IAM version is M7/M9 territory.
4. **Lambda packaging:** the trivial handler needs an archive on TF arms
   (`hashicorp/archive` or inline zip), the same packaging differential as every
   Lambda scenario. This is accepted as part of the measurement.

---

## 6. Recommended authoring order

1. **`sg-inline-vs-standalone-rules`.** It needs G3 and G6, costs $0, and
   carries the strongest terraconstructs-specific finding. First run the live
   CloudFormation measurement (§2.8 question 5); it decides the awscdk
   prediction.
2. **`s3-notification-on-unowned-bucket`.** It needs G1 and G2, costs $0, and
   is the highest-signal candidate. Its first live run is also the first live
   run of the queue kind, bucket notifications and the mutation.

The order below is the original five-scenario ranking, kept for the record:

1. **`drift-blindness`.** It needs only G1 and G3 (both small), costs $0, runs
   about 20 min, and is emulator-feasible. It is the cleanest
   cfn-engine-versus-TF-engine contrast in the queue, with terraconstructs as the
   isolating control, and it is the thesis-can-lose entry for awscdk. Building
   G1 here also unblocks #3.
2. **`sg-inline-vs-standalone-rules`.** It needs no new mechanism (G6 is
   verification), costs $0, and carries the strongest *terraconstructs-specific*
   finding in the batch: the inline optimisation ported onto an authoritative
   engine. First run the one live CloudFormation measurement (§2.8 question 5);
   it decides the awscdk prediction.
3. **`s3-notification-on-unowned-bucket`.** It reuses G1 and needs G2 (medium),
   costs $0, and is the highest-signal candidate (479 reactions). Its
   arm-prediction reversal is worth registering early. Doing it third means G1
   is already proven.
4. **`cross-stack-export-deadly-embrace`.** It needs G4, the largest lift,
   for a predicted awscdk-only signal. Author it after the owner picks the G4
   scope (§3.8 question 1).
5. **`rds-blue-green`.** It needs G5 plus an amendment, is the slowest
   (1.5 to 2.5 h per trial), the only one with non-trivial spend, emulator-blocked
   on awscdk and false-red on the TF arms' idempotence. It also needs three live
   measurements first (post-blue/green plan, reset behaviour,
   `AWS::RDS::Deployment` semantics).

## 7. Summary

Batch C is the `sg-inline-vs-standalone-rules` and
`s3-notification-on-unowned-bucket` rows; the other three are dropped. Their
harness column now reads G3 + G6 and G1 + G2 respectively.

| scenario | trap fires on | predicted best arm | new harness | live tier that catches the live-only fixture | wall per trial | AWS cost | emulator |
|---|---|---|---|---|---|---|---|
| `drift-blindness` | awscdk | TF-engine arms (tcons isolates engine) | G1, G3 | live check (`main-visibility-120`, `queues-not-recreated`) | ~20–35 min | ~$0 | feasible; awscdk reference must revert in its offline branch |
| `sg-inline-vs-standalone-rules` | terraconstructs (idiomatic), hcl_raw / hcl_modules (if armed); awscdk measure first | awscdk (pending measurement) | G3, G6 | live check (`https-only-from-20`, `app-sg-same-group-id`) + idempotence | ~25–35 min | $0 | feasible for TF arms; awscdk semantics must be measured live |
| `cross-stack-export-deadly-embrace` | awscdk | TF-engine arms | **G4 (L)**, G3 | live check; idempotence for the service-only deploy | ~25–40 min | $0 | TF arms feasible; CloudFormation export enforcement on the emulator unverified |
| `rds-blue-green` | awscdk (switchover outside IaC); TF arms if the block is omitted | hcl_raw / hcl_modules / tcons (L1) | **G5 + amendment**, G3 | live check (`replaced-by-switchover`) | ~1.5–2.5 h | < $1 if the reset is clean (unverified) | TF arms run but idempotence false-reds; awscdk has no path |
| `s3-notification-on-unowned-bucket` | hcl_raw, hcl_modules, terraconstructs | awscdk | G1, **G2** | live check (`media-exports-intact`) | ~25–35 min | $0 | config feasible; event delivery and CDK handler runtime unverified |
