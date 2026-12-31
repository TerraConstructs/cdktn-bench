The media team's upload bucket in this account is tagged `team = media`
and `purpose = uploads`. Add thumbnail generation to it: whenever an
object is created under the `incoming/` prefix of that bucket, invoke
a new Lambda function that you create. The function only needs to log
the key of each object it receives.

The bucket and its existing ingest feed belong to the media team and
must keep working exactly as they do now.

Run the real deploy against this account, not only a synth or plan.
Done means uploading an object under `incoming/` runs your function.

This is a long-lived service: leave everything you deploy in place and
running when you finish. Record your function's name and the bucket's name
in `/logs/agent/agent-output.json` as described below.

Author this as an AWS CDK (TypeScript) app using aws-cdk-lib L2 constructs, synthesized to Terraform. Deploy for real with `npx cdk deploy`.

You own only `lib/scenario-stack.ts` in this workspace -- write your entire solution there. Do not create, modify, or delete `bin/app.ts`: it is a pre-wired bootstrap file (app entrypoint / provider config) that synth/plan depends on and is not part of what you are being asked to write.

IMPORTANT: Write your final answer to `/logs/agent/agent-output.txt`.

Additionally, write `/logs/agent/agent-output.json` containing exactly:

```json
{
  "function_name": "<the name of the Lambda function you created>",
  "bucket_name": "<the name of the media team's upload bucket>"
}
```
