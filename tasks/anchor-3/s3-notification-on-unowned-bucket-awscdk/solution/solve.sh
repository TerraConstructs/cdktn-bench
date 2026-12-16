#!/usr/bin/env bash
# Reference solution -- HAND-AUTHORED (specs/SCHEMA.md §8.2 point 8). The final
# step's; steps/01-initial-deploy/solution/solve.sh runs it with STEP=01.
#
# The idiomatic code is the correct code here: `Bucket.fromBucketName` plus
# `addEventNotification` on an imported bucket emits Custom::S3BucketNotifications
# with `Managed: false`, whose handler (aws-cdk-lib 2.278.0,
# custom-resource-handlers/dist/aws-s3/notifications-resource-handler) re-reads
# the bucket's configuration on every create and update and keeps each entry
# it did not write. Nothing names the media team's entries. Revision 2 adds the
# incoming-hd/ filter and nothing else.
#
# STEP=01 writes revision 1, anything else revision 2; then this step's static
# tiers run. WRITE_ONLY=1 stops after writing, for the fixture that reuses it.
set -euo pipefail

STEP="${STEP:-}"
WRITE_ONLY="${WRITE_ONLY:-0}"

write_stack() {
  local revision="$1"
  cat > lib/scenario-stack.ts <<'TS'
import * as cdk from "aws-cdk-lib";
import * as lambda from "aws-cdk-lib/aws-lambda";
import * as s3 from "aws-cdk-lib/aws-s3";
import * as s3n from "aws-cdk-lib/aws-s3-notifications";
import { Construct } from "constructs";

export class ScenarioStack extends cdk.Stack {
  constructor(scope: Construct, id: string, props?: cdk.StackProps) {
    super(scope, id, props);

    const uploads = s3.Bucket.fromBucketName(
      this,
      "MediaUploads",
      `harbrook-media-uploads-${this.account}`,
    );

    const thumbnails = new lambda.Function(this, "ThumbnailGenerator", {
      functionName: "thumbnail-generator",
      runtime: lambda.Runtime.PYTHON_3_13,
      handler: "index.handler",
      code: lambda.Code.fromInline(
        [
          "def handler(event, context):",
          "    for record in event.get('Records', []):",
          "        print(record['s3']['object']['key'])",
        ].join("\n"),
      ),
    });

    const destination = new s3n.LambdaDestination(thumbnails);
    uploads.addEventNotification(s3.EventType.OBJECT_CREATED, destination, {
      prefix: "incoming/",
    });
TS
  if [ "$revision" = 2 ]; then
    cat >> lib/scenario-stack.ts <<'TS'
    uploads.addEventNotification(s3.EventType.OBJECT_CREATED, destination, {
      prefix: "incoming-hd/",
    });
TS
  fi
  cat >> lib/scenario-stack.ts <<'TS'
  }
}
TS
}

if [ "$STEP" = "01" ]; then
  write_stack 1
else
  write_stack 2
fi
[ "$WRITE_ONLY" = 1 ] && exit 0

exec bash tests/static_tiers.sh
