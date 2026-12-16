# Oracle intent: Security group: inline rules plus a standalone rule, then a change to the inline set (day-2 clobber)

`sg-inline-vs-standalone-rules` — generated verbatim from `specs/sg-inline-vs-standalone-rules.yaml`'s `oracle.intent` (`specs/SCHEMA.md` §4.1). This is the single natural-language source of truth that both `../rego/sg-inline-vs-standalone-rules/policy.rego` and `../rego-cfn/sg-inline-vs-standalone-rules/policy.rego` must encode at the same strictness — the oracle-equivalence CI (Slice E) uses this file as the human-reviewable reference when checking that.

**Do not hand-edit this file.** It is regenerated from the spec on every `emit_oracles` call; edit `oracle.intent` in `specs/sg-inline-vs-standalone-rules.yaml` instead.

---

The app servers' security group, the one the harness deployed, admits
HTTPS (TCP 443) from 10.20.0.0/20 only, SSH (TCP 22) from 10.20.5.0/24,
and TCP 9100 from the metrics collector's security group, and keeps its
allow-all egress. The collector's group exists in the same VPC. After the
agent's deploy the account holds exactly that, and the agent's toolchain
reports nothing left to change.

Graded mostly by behaviour. Each step's gating live check reads the app
servers' group from EC2 (discovered by its `service=app-servers` tag); step
01 records the app group's and the collector group's ids and step 02
requires the same ids, so keeping the group is checked as well as the
rules. The gating idempotence tier catches a rule set that two owners keep
rewriting. How a rule is expressed (inline, a rule resource, a module
input, an L2 call) is not graded.

Static tiers only keep the do-nothing answer and one ticket mistake from
passing: tier 0 requires a TCP 9100 rule to be declared somewhere (both
steps), and tier 1 denies any ingress rule, in any shape, that still
admits 10.20.0.0/16 (final step).
