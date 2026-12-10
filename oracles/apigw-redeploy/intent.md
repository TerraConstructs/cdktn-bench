# Oracle intent: API Gateway REST API: deploy, confirm, modify, re-deploy (day-2 iteration)

`apigw-redeploy` — generated verbatim from `specs/apigw-redeploy.yaml`'s `oracle.intent` (`specs/SCHEMA.md` §4.1). This is the single natural-language source of truth that both `../rego/apigw-redeploy/policy.rego` and `../rego-cfn/apigw-redeploy/policy.rego` must encode at the same strictness — the oracle-equivalence CI (Slice E) uses this file as the human-reviewable reference when checking that.

**Do not hand-edit this file.** It is regenerated from the spec on every `emit_oracles` call; edit `oracle.intent` in `specs/apigw-redeploy.yaml` instead.

---

Exactly one API Gateway REST API exists, deployed to a stage named `prod`, implementing three routes in its final state: `GET /hello` and `GET /version`, each with an AWS_PROXY Lambda integration to a real Lambda function, and `GET /status`, with a MOCK integration (no Lambda) returning the fixed JSON body `{"status": "ok", "routes": 3}`. The API's deployment depends on every route's method (CFN DependsOn / TF depends_on or triggers references): it must not be able to provision before, or without picking up, any route.
Whether the change actually reached the stage is graded by outcome, not by mechanism: step 02's live_check.py (gating) requests `GET /status`, `GET /hello` and `GET /version` on the deployed `prod` stage after the agent's own deploy. Any way of making the deployment follow the API's configuration passes (a `triggers` map under any key, `replace_triggered_by`, CDK's hashed logical id, terraconstructs' automatic hash); none is required statically, and step 01 is graded as a correct day-1 deployment with no redeploy mechanism asked of it.
