# Per-assertion checks: `verifier/checks.json`

Every generated verifier (`tests/tiers.py`, emitted by
`generator/verify_py.py`) writes `checks.json` into the verifier log dir, beside
the transcript harbor stores as `verifier/test-stdout.txt`. It is a JSON list,
in evaluation order, of every check the run reached:

```json
{"tier": "1", "name": "policy.rego:1653", "status": "fail", "detail": "<deny message>"}
```

`status` is one of `pass`, `fail`, `not_verifiable`, `error`, `skipped`. The
file is rewritten whole after every check, so a run that voids or dies midway
still leaves what it reached. It is **evidence only**: no verdict and no reward
reads it. Reward, `tier1_status` and every live-tier outcome are computed
exactly as they were before the file existed, and the transcript lines old
parsers read (`PASS [name]`, `DENY: ...`, `== summary: ... ==`) are unchanged.
DECISIONS.md Amendment 55 records the decision.

## What each tier records

| Tier | `name` | Entries |
|---|---|---|
| `preflight` | `aws-credentials`, `seed-deploy-receipt` | an `error` when the run voids before grading |
| `0` | `toolchain:<label>`, `module-sources`, `artifact` | a toolchain step that failed is the tier-0-equivalent catch |
| `0` | the `structural_assert` name | one per assert; an unresolvable assert is a `fail` whose detail says so |
| `1` | `<policy file>:<line>` | one per `deny` rule, named by the line its head sits on: `pass` when it produced nothing, one `fail` per message otherwise |
| `1` | `not_verifiable` | one per fact the policy's optional `not_verifiable` rule reports |
| `1` | `tier1` | one `error`/`skipped` entry carrying the bundled status when OPA did not grade (`TOOL_MISSING`, `SKIPPED_STUB`, `ENGINE_ERROR`, `SKIPPED_NO_ASSERTS`) |
| `live_check` | the live check's own assertion names | whatever `tests/live_check.py` lists under `checks` in its result document |
| `neighbours` | the neighbour's `id` | one per declared neighbour: `pass`, `fail` (destroyed or changed) or `not_verifiable` (`docs/out-of-band-neighbours.md`) |
| `live_check`, `idempotence`, `neighbours`, `teardown` | `outcome` | one entry per tier that ran, carrying its unchanged `outcome` string and `gating` |

Statuses for an `outcome` entry: the tier's positive outcome is `pass`,
`not_verifiable` stays `not_verifiable`, `run_invalid` is `error`, and anything
else (`fail`, `fail_stale`, `pending_changes`, ...) is `fail`.

## How tier 1 is split per rule

Every policy under `oracles/rego/**` and `oracles/rego-cfn/**` writes each
violation rule with the one head form `deny contains msg if {` at column 0. The
verifier writes `tier1-per-rule.rego` into the log dir: the policy with each
such head renamed `__cdktn_rule_<line>`, and `deny` rebuilt as their union so a
rule that reads `deny` still sees every violation. One `opa eval` of that file
returns each rule's own messages. The union is compared with the bundled `deny`
set the verdict came from; a split that fails or disagrees is recorded as one
`per-rule-split` `error` entry and the bundled messages are recorded under the
name `deny` instead, so no violation goes missing. The oracle itself is never
rewritten.

## Live checks

`tests/_live_lib.py` provides `Checks`. A hand-authored `tests/live_check.py`
records each assertion with `checks.check(name, held, detail)` (`True`, `False`
or `None` for not_verifiable), keeps evaluating the assertions that do not
depend on a failed one, records `checks.skip(name, why)` for those that do, and
attaches the list to its result with `checks.attach(result)`. Every
hand-authored live check does this, and its `outcome`, `reason` and `failures`
are the same with or without the recording;
`generator/tests/test_live_check_assertions.py` pins both per branch, against
`generator/tests/fixtures/live-check-verdicts.json`. The result's `outcome`
stays the only thing the gate reads. `apigw-redeploy` keeps each route's poll
samples under `probes`, because `checks` is reserved for the assertion list.

## Downstream

`gates/emit_result.py::read_tier_evidence` copies the list onto the row as
`tier_evidence.checks` (`metrics/result_schema.json`, optional). `make metrics`
renders a catch-attribution table per scenario and arm: for each failed trial,
the first gating check that fired and the others that also fired.
`gates/oracle_falsifiability.py` prints, per broken fixture, whether the first
check that fired sits at the tier its catch declares (reported, not gating).
