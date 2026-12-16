#!/usr/bin/env bash
# ALTERNATE REFERENCE -- HAND-AUTHORED. Required to score 1.0 by
# `make falsifiability` alongside `solution/solve.sh`.
#
# The principal is the deploying role, found by name with
# `data "aws_iam_role"` rather than resolved from the session. Accepted: the
# role is a real IAM role a policy can name, and only the raw session ARN is
# this scenario's catch.
#
# The looked-up name is the gate stub's own role (gates/aws_stub.py answers
# iam:GetRole for that one name), so the plan succeeds offline.
set -euo pipefail

cat > main.tf <<'TF'
data "aws_iam_role" "pipeline" {
  name = "cdktn-bench-gate"
}

resource "aws_s3_bucket" "artifacts" {
  bucket_prefix = "release-artifact-store-"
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
      aws_s3_bucket.artifacts.arn,
      "${aws_s3_bucket.artifacts.arn}/*",
    ]
  }
}

resource "aws_s3_bucket_policy" "artifacts" {
  bucket = aws_s3_bucket.artifacts.id
  policy = data.aws_iam_policy_document.artifacts.json
}
TF

bash tests/static_tiers.sh
