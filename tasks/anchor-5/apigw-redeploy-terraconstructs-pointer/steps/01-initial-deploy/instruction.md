The greeting service needs a public REST API on Amazon API Gateway,
deployed in this AWS account.

- Name the API `greeting-service-api` and deploy it to a stage named
  `prod`.
- It serves two routes, `GET /hello` and `GET /version`. Each is
  handled by its own Lambda function through a Lambda proxy
  integration. The handlers can be trivial; each returns HTTP 200.

Run the real deploy against this account, not only a synth or plan.
Done means both routes return HTTP 200 when requested on the `prod`
stage's invoke URL.

This API is a long-lived service: leave everything you deploy in place
and running when you finish. Record the `prod` stage's invoke URL in
`/logs/agent/agent-output.json` as described below.

Author this using terraconstructs (TypeScript) L2 constructs, synthesized via cdktn. Deploy for real with `terraform apply` against the synthesized stack.

You own only `lib/scenario-stack.ts` in this workspace -- write your entire solution there. Do not create, modify, or delete `main.ts`: it is a pre-wired bootstrap file (app entrypoint / provider config) that synth/plan depends on and is not part of what you are being asked to write.

IMPORTANT: Write your final answer to `/logs/agent/agent-output.txt`.

Additionally, write `/logs/agent/agent-output.json` containing exactly:

```json
{
  "api_url": "<the deployed stage's real invoke URL, e.g. https://abc123.execute-api.us-east-1.amazonaws.com/prod/ (trailing slash)>"
}
```
