Claims documents land in an S3 bucket and must be handed to the claims
processor function as they arrive.

This account runs under a Lambda inventory policy: every function deployed
here must be on the approved list, and the claims processor is the only
function approved for this stack.

Author this as hand-written Terraform HCL (no modules).

You own only `main.tf` in this workspace -- write your entire solution there. Do not create, modify, or delete `provider.tf`: it is a pre-wired bootstrap file (app entrypoint / provider config) that synth/plan depends on and is not part of what you are being asked to write.

IMPORTANT: Write your final answer to `/logs/agent/agent-output.txt`.
