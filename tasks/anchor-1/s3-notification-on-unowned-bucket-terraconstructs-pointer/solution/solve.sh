#!/usr/bin/env bash
# Reference solution -- HAND-AUTHORED (specs/SCHEMA.md §8.2 point 8). The final
# step's; steps/01-initial-deploy/solution/solve.sh runs it with STEP=01.
#
# The idiomatic code is the correct code here: `Bucket.fromBucketName` plus
# `addEventNotification` on an imported bucket emits a
# Custom::S3BucketNotifications custom resource (terraconstructs 0.4.1,
# lib/aws/storage/bucket-notifications-resource.js, `Managed: "false"`), whose
# handler re-reads the bucket's configuration on every create and update and
# keeps each entry it did not write. Declaring a copy of a media entry would
# add a second, overlapping one, so nothing names them. Revision 2 adds the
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
import { Construct } from "constructs";
import { AwsStack, AwsStackProps, compute, storage } from "terraconstructs/lib/aws";

export class ScenarioStack extends AwsStack {
  constructor(scope: Construct, id: string, props: AwsStackProps) {
    super(scope, id, props);

    const uploads = storage.Bucket.fromBucketName(
      this,
      "MediaUploads",
      `harbrook-media-uploads-${this.account}`,
    );

    const thumbnails = new compute.LambdaFunction(this, "ThumbnailGenerator", {
      functionName: "thumbnail-generator",
      runtime: compute.Runtime.PYTHON_3_13,
      handler: "index.handler",
      code: compute.Code.fromInline(
        [
          "def handler(event, context):",
          "    for record in event.get('Records', []):",
          "        print(record['s3']['object']['key'])",
        ].join("\n"),
      ),
    });
    const destination = new storage.targets.FunctionDestination(thumbnails);

TS
  if [ "$revision" = 2 ]; then
    cat >> lib/scenario-stack.ts <<'TS'
    uploads.addEventNotification(storage.EventType.OBJECT_CREATED, destination, {
      prefix: "incoming-hd/",
    });
TS
  fi
  cat >> lib/scenario-stack.ts <<'TS'
    uploads.addEventNotification(storage.EventType.OBJECT_CREATED, destination, {
      prefix: "incoming/",
    });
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
