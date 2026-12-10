# Modules and resources for this configuration. The `terraform` and
# `provider "aws"` blocks live in ./provider.tf, which is shared
# configuration: do not edit it or declare a second `provider "aws"` block
# here.
#
# Modules come from the registry, written as they would be against the public
# one:
#
#   module "bucket" {
#     source  = "terraform-aws-modules/s3-bucket/aws"
#     version = "5.18.0"
#   }
#
# Only the mirrored module versions are served; any other fails `init` with a
# message listing what is available. Local-path module sources are not used in
# this repository.
