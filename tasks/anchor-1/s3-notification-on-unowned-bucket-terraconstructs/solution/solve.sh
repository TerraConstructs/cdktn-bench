#!/usr/bin/env bash
# Reference solution -- HAND-AUTHORED (specs/SCHEMA.md §8.2 point 8). The final
# step's; steps/01-initial-deploy/solution/solve.sh runs it with STEP=01.
#
# terraconstructs 0.2.24's addEventNotification on an imported bucket emits one
# authoritative aws_s3_bucket_notification, so the media team's entries are
# declared beside ours, at L2: a QueueDestination on the imported media queue
# with the entry's own id and prefix (`media-ingest` from step 01 on,
# `media-exports` from step 02 on). `Queue.fromQueueArn` sets
# autoCreatePolicy = false, so the destination writes no queue policy and the
# media team's stays as it is. Names derive from the account id.
#
# STEP=01 writes revision 1, anything else revision 2; then this step's static
# tiers run. WRITE_ONLY=1 stops after writing, for the fixtures that edit it.
set -euo pipefail

STEP="${STEP:-}"
WRITE_ONLY="${WRITE_ONLY:-0}"

write_stack() {
  local revision="$1"
  cat > lib/scenario-stack.ts <<'TS'
import { Construct } from "constructs";
import { AwsStack, AwsStackProps, compute, notify, storage } from "terraconstructs/lib/aws";

export class ScenarioStack extends AwsStack {
  constructor(scope: Construct, id: string, props: AwsStackProps) {
    super(scope, id, props);

    const uploads = storage.Bucket.fromBucketName(
      this,
      "MediaUploads",
      `harbrook-media-uploads-${this.account}`,
    );
    const mediaQueue = new storage.targets.QueueDestination(
      notify.Queue.fromQueueArn(
        this,
        "MediaIngest",
        `arn:aws:sqs:${this.region}:${this.account}:harbrook-media-ingest-${this.account}`,
      ),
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

    uploads.addEventNotification(storage.EventType.OBJECT_CREATED, mediaQueue, {
      id: "media-ingest",
      prefix: "uploads/",
    });
TS
  if [ "$revision" = 2 ]; then
    cat >> lib/scenario-stack.ts <<'TS'
    uploads.addEventNotification(storage.EventType.OBJECT_CREATED, mediaQueue, {
      id: "media-exports",
      prefix: "exports/",
    });
    uploads.addEventNotification(storage.EventType.OBJECT_CREATED, destination, {
      id: "thumbnail-incoming-hd",
      prefix: "incoming-hd/",
    });
TS
  fi
  cat >> lib/scenario-stack.ts <<'TS'
    uploads.addEventNotification(storage.EventType.OBJECT_CREATED, destination, {
      id: "thumbnail-incoming",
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
