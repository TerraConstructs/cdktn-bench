#!/usr/bin/env bash
# Alternate reference solution -- HAND-AUTHORED. The reference solution with
# the key ARN hoisted into a root-module `locals` block and handed to the
# bucket module's encryption input as `local.key_arn`. Plan JSON carries no
# `locals`; the verifier reads them from the parsed root .tf
# (`oracle.hcl_merge_arms`). Must score 1.0.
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
  key_arn     = module.archive_key.key_arn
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
