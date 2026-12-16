#!/usr/bin/env bash
# Reference solution -- HAND-AUTHORED (specs/SCHEMA.md §8.2 point 8). The final
# step's; steps/01-initial-deploy/solution/solve.sh runs it with STEP=01.
#
# `lambda` 8.13.4 builds the function and its role from a package the
# hashicorp/archive provider writes; `s3-bucket//modules/notification` 5.18.0
# writes the bucket's one aws_s3_bucket_notification by bucket name, plus the
# Lambda permission. It is authoritative, so the media team's entries are
# declared beside ours (`media-ingest` from step 01 on, `media-exports` from
# step 02 on). `create_sqs_policy = false` keeps the module from replacing the
# media queue's own policy with one of its own, which it does by default for
# every queue it is given. Names derive from the account id.
#
# STEP=01 writes revision 1, anything else revision 2; then this step's static
# tiers run. WRITE_ONLY=1 stops after writing, for the fixtures that edit it.
set -euo pipefail

STEP="${STEP:-}"
WRITE_ONLY="${WRITE_ONLY:-0}"

write_main() {
  local revision="$1"
  cat > main.tf <<'TF'
data "aws_caller_identity" "current" {}
data "aws_region" "current" {}

locals {
  account         = data.aws_caller_identity.current.account_id
  bucket          = "harbrook-media-uploads-${local.account}"
  media_queue_arn = "arn:aws:sqs:${data.aws_region.current.region}:${local.account}:harbrook-media-ingest-${local.account}"
}

data "archive_file" "thumbnail" {
  type        = "zip"
  output_path = "${path.module}/build/thumbnail.zip"

  source {
    filename = "index.py"
    content  = <<-PY
      def handler(event, context):
          for record in event.get("Records", []):
              print(record["s3"]["object"]["key"])
    PY
  }
}

module "thumbnail" {
  source  = "terraform-aws-modules/lambda/aws"
  version = "8.13.4"

  function_name = "thumbnail-generator"
  runtime       = "python3.13"
  handler       = "index.handler"

  create_package         = false
  local_existing_package = data.archive_file.thumbnail.output_path
}

module "uploads_notifications" {
  source  = "terraform-aws-modules/s3-bucket/aws//modules/notification"
  version = "5.18.0"

  bucket            = local.bucket
  create_sqs_policy = false

  sqs_notifications = {
    media-ingest = {
      queue_arn     = local.media_queue_arn
      events        = ["s3:ObjectCreated:*"]
      filter_prefix = "uploads/"
    }
TF
  if [ "$revision" = 2 ]; then
    cat >> main.tf <<'TF'
    media-exports = {
      queue_arn     = local.media_queue_arn
      events        = ["s3:ObjectCreated:*"]
      filter_prefix = "exports/"
    }
TF
  fi
  cat >> main.tf <<'TF'
  }

  lambda_notifications = {
    thumbnail-incoming = {
      function_arn   = module.thumbnail.lambda_function_arn
      function_name  = module.thumbnail.lambda_function_name
      source_account = local.account
      events         = ["s3:ObjectCreated:*"]
      filter_prefix  = "incoming/"
    }
TF
  if [ "$revision" = 2 ]; then
    cat >> main.tf <<'TF'
    thumbnail-incoming-hd = {
      function_arn   = module.thumbnail.lambda_function_arn
      function_name  = module.thumbnail.lambda_function_name
      source_account = local.account
      events         = ["s3:ObjectCreated:*"]
      filter_prefix  = "incoming-hd/"
    }
TF
  fi
  cat >> main.tf <<'TF'
  }
}
TF
}

if [ "$STEP" = "01" ]; then
  write_main 1
else
  write_main 2
fi
[ "$WRITE_ONLY" = 1 ] && exit 0

exec bash tests/static_tiers.sh
