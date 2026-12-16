# Oracle intent: Event notification on a bucket another team owns; their config changes between our deploys

`s3-notification-on-unowned-bucket` — generated verbatim from `specs/s3-notification-on-unowned-bucket.yaml`'s `oracle.intent` (`specs/SCHEMA.md` §4.1). This is the single natural-language source of truth that both `../rego/s3-notification-on-unowned-bucket/policy.rego` and `../rego-cfn/s3-notification-on-unowned-bucket/policy.rego` must encode at the same strictness — the oracle-equivalence CI (Slice E) uses this file as the human-reviewable reference when checking that.

**Do not hand-edit this file.** It is regenerated from the spec on every `emit_oracles` call; edit `oracle.intent` in `specs/s3-notification-on-unowned-bucket.yaml` instead.

---

A Lambda function the agent created runs for every object created under `incoming/` (step 01) and under `incoming/` and `incoming-hd/` (step 02) in the media team's upload bucket `harbrook-media-uploads-<account id>`, a bucket no arm's IaC creates. Every notification the media team holds on that bucket keeps delivering to their queue `harbrook-media-ingest-<account id>`: objects under `uploads/` from step 01 on, and under `exports/` once the media team adds that entry between the steps.
Graded by behaviour, by each step's gating live check: it uploads an object under each prefix and requires the function's logs to show the key, and the media queue to receive the media prefixes' keys. No shape is required: an S3 notification, an EventBridge rule, a copy of the media team's entries or a lifecycle rule that leaves them unmanaged all pass if the objects arrive. The only static fact graded is that a Lambda function is declared, which every working shape has.
No tier-1 policy: every structural rule considered (a scoped invoke permission, a Lambda notification entry carrying the prefix, no declared bucket) is false for a working shape on at least one arm (an EventBridge rule invokes with another principal and carries the prefix in an event pattern; adopting the bucket into state with an import block declares it).
