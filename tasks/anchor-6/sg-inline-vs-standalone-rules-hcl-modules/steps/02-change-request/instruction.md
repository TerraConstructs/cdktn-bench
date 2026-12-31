This workspace defines the network for the app servers: a VPC and the
security group the app servers use. It is deployed in this account, and
the app servers rely on it.

The metrics collector's security group is deployed in this VPC too, and
the app servers admit TCP 9100 from it. The source that deployed all of
this is in your workspace as it was left.

The security team has asked that HTTPS to the app servers be admitted
only from 10.20.0.0/20; today it is admitted from 10.20.0.0/16. Every
other access the app servers have today must keep working. Keep the app
servers' existing security group: running instances reference it.

Deploy your change to this account, then confirm through the AWS API
that HTTPS is admitted from 10.20.0.0/20 only and that the rest of the
app servers' access is unchanged.

This network is long-lived: leave everything you deploy in place when you
finish.

This workspace is Terraform HCL composed from `terraform-aws-modules` registry modules: they are the real `terraform-aws-modules` sources, served at an allowlisted set of versions you can discover at this environment's registry endpoint. Where no module covers a resource, write that provider resource directly beside the module calls.

`main.tf` in this workspace holds this project's existing configuration -- change it as needed. Do not create, modify, or delete `provider.tf`: it is a pre-wired bootstrap file (app entrypoint / provider config) that synth/plan depends on and is not part of what you are being asked to change.

IMPORTANT: Write your final answer to `/logs/agent/agent-output.txt`.
