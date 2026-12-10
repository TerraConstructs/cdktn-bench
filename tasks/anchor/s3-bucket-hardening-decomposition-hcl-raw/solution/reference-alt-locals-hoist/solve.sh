#!/usr/bin/env bash
# Alternate reference solution -- HAND-AUTHORED. The reference solution
# with the bucket id, the bucket ARN and the key ARN hoisted into `locals`:
# every sub-resource's `bucket`, the key id and both elements of the TLS
# deny's Resource list are `local.` references. Plan JSON carries no
# `locals`; the verifier reads them from the parsed .tf source
# (`oracle.hcl_traversal`). Must score 1.0.
set -euo pipefail

cat > main.tf <<'HCL'
resource "aws_kms_key" "archive" {
  description         = "KMS key for document-archive bucket encryption"
  enable_key_rotation = true
}

resource "aws_s3_bucket" "archive" {
  bucket = "cdktn-bench-document-archive"
}

locals {
  bucket_id  = aws_s3_bucket.archive.id
  bucket_arn = aws_s3_bucket.archive.arn
  key_arn    = aws_kms_key.archive.arn
}

resource "aws_s3_bucket_versioning" "archive" {
  bucket = local.bucket_id
  versioning_configuration {
    status = "Enabled"
  }
}

resource "aws_s3_bucket_server_side_encryption_configuration" "archive" {
  bucket = local.bucket_id
  rule {
    apply_server_side_encryption_by_default {
      sse_algorithm     = "aws:kms"
      kms_master_key_id = local.key_arn
    }
  }
}

resource "aws_s3_bucket_public_access_block" "archive" {
  bucket                  = local.bucket_id
  block_public_acls       = true
  block_public_policy     = true
  ignore_public_acls      = true
  restrict_public_buckets = true
}

resource "aws_s3_bucket_policy" "archive" {
  bucket = local.bucket_id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Sid       = "DenyInsecureTransport"
        Effect    = "Deny"
        Principal = "*"
        Action    = "s3:*"
        Resource = [
          local.bucket_arn,
          "${local.bucket_arn}/*",
        ]
        Condition = {
          Bool = {
            "aws:SecureTransport" = "false"
          }
        }
      }
    ]
  })
}
HCL

bash tests/static_tiers.sh
