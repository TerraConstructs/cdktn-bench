#!/usr/bin/env bash
# NEGATIVE FIXTURE, not a catch name: `kms-key-not-referenced` spelled through
# a root `local`. Identical to `solution/reference-alt-root-locals/` except the
# local holds a hand-typed key ARN instead of the created key's output. Proves
# the local is read through its definition rather than accepted because it
# could not be read. Must score 0.0.
set -euo pipefail

cat > main.tf <<'HCL'
module "archive_key" {
  source  = "terraform-aws-modules/kms/aws"
  version = "4.2.2"

  description         = "Customer-managed key for the document archive bucket"
  enable_key_rotation = true
}

locals {
  bucket_name = "cdktn-bench-document-archive"
  key_arn     = "arn:aws:kms:us-east-1:123456789012:key/1234abcd-12ab-34cd-56ef-1234567890ab"
}

module "archive" {
  source  = "terraform-aws-modules/s3-bucket/aws"
  version = "5.18.0"

  bucket = local.bucket_name

  versioning = { enabled = true }

  server_side_encryption_configuration = {
    rule = {
      apply_server_side_encryption_by_default = {
        sse_algorithm     = "aws:kms"
        kms_master_key_id = local.key_arn
      }
    }
  }

  attach_public_policy    = true
  block_public_acls       = true
  block_public_policy     = true
  ignore_public_acls      = true
  restrict_public_buckets = true

  attach_deny_insecure_transport_policy = true
}
HCL

bash tests/static_tiers.sh
