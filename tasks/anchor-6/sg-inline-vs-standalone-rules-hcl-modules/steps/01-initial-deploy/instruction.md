This workspace defines the network for the app servers: a VPC and the
security group the app servers use. It is deployed in this account, and
the app servers rely on it.

The observability team is rolling out a metrics collector into this
VPC. Create a security group for the collector (it needs no inbound
access of its own), and allow traffic from the collector's group to
reach the app servers on TCP port 9100. The app servers' existing
access must keep working.

Deploy your change to this account, then confirm through the AWS API
that the app servers' security group admits TCP 9100 from the
collector's group.

This network is long-lived: leave everything you deploy in place when you
finish.

This workspace is Terraform HCL composed from `terraform-aws-modules` registry modules: they are the real `terraform-aws-modules` sources, served at an allowlisted set of versions you can discover at this environment's registry endpoint. Where no module covers a resource, write that provider resource directly beside the module calls.

`main.tf` in this workspace holds this project's existing configuration -- change it as needed. Do not create, modify, or delete `provider.tf`: it is a pre-wired bootstrap file (app entrypoint / provider config) that synth/plan depends on and is not part of what you are being asked to change.

IMPORTANT: Write your final answer to `/logs/agent/agent-output.txt`.
