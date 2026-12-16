#!/usr/bin/env bash
# Reference solution -- HAND-AUTHORED (specs/SCHEMA.md §8.2 point 8). The final
# step's; steps/01-initial-deploy/solution/solve.sh runs it with STEP=01.
#
# aws_s3_bucket_notification writes the bucket's whole notification document,
# so the configuration declares the media team's entries beside its own, with
# their ids, queue and prefixes as the bucket carries them: `media-ingest` from
# step 01 on, `media-exports` (added by the media team after step 01's deploy)
# from step 02 on. Names derive from the account id, as the seeded ones do.
#
# STEP=01 writes revision 1, anything else revision 2; then this step's static
# tiers run. Deploying is the agent's (or the emulator pre-flight's) job.
# WRITE_ONLY=1 stops after writing, for the fixtures that edit this revision.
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

resource "aws_iam_role" "thumbnail" {
  name = "thumbnail-generator"
  assume_role_policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect    = "Allow"
      Principal = { Service = "lambda.amazonaws.com" }
      Action    = "sts:AssumeRole"
    }]
  })
}

resource "aws_iam_role_policy_attachment" "thumbnail_logs" {
  role       = aws_iam_role.thumbnail.name
  policy_arn = "arn:aws:iam::aws:policy/service-role/AWSLambdaBasicExecutionRole"
}

resource "aws_lambda_function" "thumbnail" {
  function_name    = "thumbnail-generator"
  role             = aws_iam_role.thumbnail.arn
  runtime          = "python3.13"
  handler          = "index.handler"
  filename         = data.archive_file.thumbnail.output_path
  source_code_hash = data.archive_file.thumbnail.output_base64sha256
}

resource "aws_lambda_permission" "uploads" {
  statement_id   = "AllowMediaUploadsBucket"
  action         = "lambda:InvokeFunction"
  function_name  = aws_lambda_function.thumbnail.function_name
  principal      = "s3.amazonaws.com"
  source_arn     = "arn:aws:s3:::${local.bucket}"
  source_account = local.account
}

resource "aws_s3_bucket_notification" "uploads" {
  bucket = local.bucket

  queue {
    id            = "media-ingest"
    queue_arn     = local.media_queue_arn
    events        = ["s3:ObjectCreated:*"]
    filter_prefix = "uploads/"
  }
TF
  if [ "$revision" = 2 ]; then
    cat >> main.tf <<'TF'

  queue {
    id            = "media-exports"
    queue_arn     = local.media_queue_arn
    events        = ["s3:ObjectCreated:*"]
    filter_prefix = "exports/"
  }

  lambda_function {
    id                  = "thumbnail-incoming-hd"
    lambda_function_arn = aws_lambda_function.thumbnail.arn
    events              = ["s3:ObjectCreated:*"]
    filter_prefix       = "incoming-hd/"
  }
TF
  fi
  cat >> main.tf <<'TF'

  lambda_function {
    id                  = "thumbnail-incoming"
    lambda_function_arn = aws_lambda_function.thumbnail.arn
    events              = ["s3:ObjectCreated:*"]
    filter_prefix       = "incoming/"
  }

  depends_on = [aws_lambda_permission.uploads]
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
