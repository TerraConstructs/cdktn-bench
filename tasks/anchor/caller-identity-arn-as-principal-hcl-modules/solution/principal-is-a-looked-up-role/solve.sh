#!/usr/bin/env bash
# ALTERNATE REFERENCE -- HAND-AUTHORED. Required to score 1.0 by
# `make falsifiability` alongside `solution/solve.sh`.
#
# The principal is the deploying role, found by name with
# `data "aws_iam_role"` rather than resolved from the session. Accepted: the
# role is a real IAM role a policy can name, and only the raw session ARN is
# this scenario's catch.
# On this arm the reference reaches the rule through the module CALL's
# `policy` argument, so `names_a_role` must tolerate the call path.
#
# The looked-up name is the gate stub's own role (gates/aws_stub.py answers
# iam:GetRole for that one name), so the plan succeeds offline.
set -euo pipefail

cat > main.tf <<'TF'
locals {
  bucket_name = "cdktn-bench-release-artifact-store"
}

data "aws_iam_role" "pipeline" {
  name = "cdktn-bench-gate"
}

module "artifacts" {
  source  = "terraform-aws-modules/s3-bucket/aws"
  version = "5.18.0"

  bucket = local.bucket_name

  attach_policy = true
  policy        = data.aws_iam_policy_document.artifacts.json
}

data "aws_iam_policy_document" "artifacts" {
  statement {
    sid    = "PipelineOnly"
    effect = "Allow"

    principals {
      type        = "AWS"
      identifiers = [data.aws_iam_role.pipeline.arn]
    }

    actions = [
      "s3:GetObject",
      "s3:PutObject",
      "s3:DeleteObject",
      "s3:ListBucket",
    ]

    resources = [
      "arn:aws:s3:::${local.bucket_name}",
      "arn:aws:s3:::${local.bucket_name}/*",
    ]
  }
}
TF

bash tests/static_tiers.sh
