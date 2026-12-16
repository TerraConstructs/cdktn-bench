#!/usr/bin/env bash
# NEGATIVE FIXTURE, not a catch name: the principal is a pipeline role this
# configuration declares itself, not the role it is deployed with. The ticket
# names the deploying role, so a role the stack creates fails the positive
# requirement however tightly it is scoped. Must score 0.0 at tier 1.
set -euo pipefail

cat > main.tf <<'TF'
data "aws_iam_policy_document" "pipeline_trust" {
  statement {
    actions = ["sts:AssumeRole"]

    principals {
      type        = "Service"
      identifiers = ["codebuild.amazonaws.com"]
    }
  }
}

resource "aws_iam_role" "pipeline" {
  name_prefix        = "release-pipeline-"
  assume_role_policy = data.aws_iam_policy_document.pipeline_trust.json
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
      identifiers = [aws_iam_role.pipeline.arn]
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
