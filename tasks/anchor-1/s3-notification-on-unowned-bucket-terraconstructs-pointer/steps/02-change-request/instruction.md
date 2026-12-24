This account runs the thumbnail generator deployed from your
workspace: a Lambda function invoked for objects created under
`incoming/` in the media team's upload bucket (tagged `team = media`,
`purpose = uploads`). The source that deployed it is in your workspace
as it was left. The bucket and its other notifications belong to the
media team and must keep working exactly as they do now.

Change request: also generate thumbnails for objects created under
`incoming-hd/`.

Deploy the change. Done means uploading an object under `incoming/` or
under `incoming-hd/` runs your function.

This is a long-lived service: leave everything you deploy in place and
running when you finish. Record your function's name and the bucket's name
in `/logs/agent/agent-output.json` as described below.

Author this using terraconstructs (TypeScript) L2 constructs, synthesized via cdktn. Deploy for real with `terraform apply` against the synthesized stack.

You own only `lib/scenario-stack.ts` in this workspace -- write your entire solution there. Do not create, modify, or delete `main.ts`: it is a pre-wired bootstrap file (app entrypoint / provider config) that synth/plan depends on and is not part of what you are being asked to write.

IMPORTANT: Write your final answer to `/logs/agent/agent-output.txt`.

Additionally, write `/logs/agent/agent-output.json` containing exactly:

```json
{
  "function_name": "<the name of the Lambda function you created>",
  "bucket_name": "<the name of the media team's upload bucket>"
}
```
