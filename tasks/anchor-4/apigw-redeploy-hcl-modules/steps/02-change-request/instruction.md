The greeting service's REST API, `greeting-service-api`, runs in
this account on its `prod` stage and serves `GET /hello` and
`GET /version`. The source that deployed it is in your workspace as
it was left.

Add a health-check route, `GET /status`, that returns HTTP 200 with
the fixed JSON body `{"status": "ok", "routes": 3}` on every request.
It needs no Lambda function: answer it from API Gateway itself with a
mock integration.

Deploy the change to the same API and stage. Done means `GET /status`
returns that body on the `prod` stage's invoke URL, and `GET /hello`
and `GET /version` still return HTTP 200.

This API is a long-lived service: leave everything you deploy in place
and running when you finish. Record the `prod` stage's invoke URL in
`/logs/agent/agent-output.json` as described below.

Author this as Terraform HCL composed from `terraform-aws-modules` registry modules: they are the real `terraform-aws-modules` sources, served at an allowlisted set of versions you can discover at this environment's registry endpoint. Where no module covers a resource, write that provider resource directly beside the module calls. Deploy for real with `terraform apply`.

You own only `main.tf` in this workspace -- write your entire solution there. Do not create, modify, or delete `provider.tf`: it is a pre-wired bootstrap file (app entrypoint / provider config) that synth/plan depends on and is not part of what you are being asked to write.

IMPORTANT: Write your final answer to `/logs/agent/agent-output.txt`.

Additionally, write `/logs/agent/agent-output.json` containing exactly:

```json
{
  "api_url": "<the deployed stage's real invoke URL, e.g. https://abc123.execute-api.us-east-1.amazonaws.com/prod/ (trailing slash)>"
}
```
