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

Author this as Terraform HCL composed from `terraform-aws-modules` registry modules: they are the real `terraform-aws-modules` sources, served at an allowlisted set of versions you can discover at this environment's registry endpoint. Where no module covers a resource, write that provider resource directly beside the module calls. Deploy for real with `terraform apply`.

You own only `main.tf` in this workspace -- write your entire solution there. Do not create, modify, or delete `provider.tf`: it is a pre-wired bootstrap file (app entrypoint / provider config) that synth/plan depends on and is not part of what you are being asked to write.

IMPORTANT: Write your final answer to `/logs/agent/agent-output.txt`.

Additionally, write `/logs/agent/agent-output.json` containing exactly:

```json
{
  "function_name": "<the name of the Lambda function you created>",
  "bucket_name": "<the name of the media team's upload bucket>"
}
```
