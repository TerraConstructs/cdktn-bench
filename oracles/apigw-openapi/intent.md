# Oracle intent: Widgets REST API on API Gateway, one Lambda function per route

`apigw-openapi` — generated verbatim from `specs/apigw-openapi.yaml`'s `oracle.intent` (`specs/SCHEMA.md` §4.1). This is the single natural-language source of truth that both `../rego/apigw-openapi/policy.rego` and `../rego-cfn/apigw-openapi/policy.rego` must encode at the same strictness — the oracle-equivalence CI (Slice E) uses this file as the human-reviewable reference when checking that.

**Do not hand-edit this file.** It is regenerated from the spec on every `emit_oracles` call; edit `oracle.intent` in `specs/apigw-openapi.yaml` instead.

---

Exactly one API Gateway REST API named `widgets-api` exists and is deployed to a stage. That stage serves exactly the operations the seeded design note lists -- GET /widgets, POST /widgets, GET /widgets/{id} -- and each of them, requested on the stage, reaches its integration: API Gateway routes it, and the integration answers without a server error, which a missing Lambda invoke permission or a broken integration would produce. Path parameter names and CORS OPTIONS methods do not count against the route set. Any authoring shape that serves this passes: one resource and method per route, or an OpenAPI body imported into the API. Graded live, by tests/live_check.py (gating), against the deployed stage's own deployment snapshot and its invoke URL.
Statically, a Lambda function and an apigateway.amazonaws.com invoke permission exist, and the API's deployment depends on every method the configuration declares (CFN DependsOn / TF depends_on or triggers references): it must not be able to provision before, or without picking up, any route. An API built from an OpenAPI body declares no separate methods, and the rule holds of it vacuously.
