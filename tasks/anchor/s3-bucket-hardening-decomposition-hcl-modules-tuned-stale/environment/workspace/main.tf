# Document archive bucket with versioning, KMS encryption, TLS-only access and no public access
#
# Modules and resources for this configuration. The `terraform` and `provider "aws"`
# blocks live in ./provider.tf, which is shared configuration: do not
# edit it or declare a second `provider "aws"` block here.
#
# Modules come from the registry, written as they would be against
# the public one (`source = "terraform-aws-modules/<name>/aws"`, with
# a `version`). Local-path module sources are not used in this
# repository.
