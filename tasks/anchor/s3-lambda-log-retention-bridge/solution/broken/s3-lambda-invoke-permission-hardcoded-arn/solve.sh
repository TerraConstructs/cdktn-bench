#!/usr/bin/env bash
# Extra negative fixture for s3-lambda-invoke-permission-scoped -- HAND-AUTHORED.
# lib/scenario-stack.ts is the awscdk arm's fixture byte for byte: SourceArn is
# present but is the literal ARN of an unrelated bucket. Every tier-0 assert
# passes; the policy, which needs a reference to a declared bucket, denies it.
set -euo pipefail

mkdir -p lib
cat > lib/scenario-stack.ts <<'TS'
import * as cdk from "aws-cdk-lib";
import { Construct } from "constructs";
import * as s3 from "aws-cdk-lib/aws-s3";
import * as lambda from "aws-cdk-lib/aws-lambda";
import * as logs from "aws-cdk-lib/aws-logs";

// Minimal notification destination that wires the event WITHOUT ever
// adding a Lambda permission -- the permission below is authored
// separately, with a hardcoded SourceArn naming a completely unrelated
// bucket (present, but not scoped to the bucket this scenario creates).
class UnscopedLambdaDestination implements s3.IBucketNotificationDestination {
  constructor(private readonly fn: lambda.IFunction) {}
  bind(_scope: Construct, _bucket: s3.IBucket): s3.BucketNotificationDestinationConfig {
    return {
      type: s3.BucketNotificationDestinationType.LAMBDA,
      arn: this.fn.functionArn,
    };
  }
}

export class ScenarioStack extends cdk.Stack {
  constructor(scope: Construct, id: string, props?: cdk.StackProps) {
    super(scope, id, props);

    const bucket = new s3.Bucket(this, "UploadBucket");

    const fn = new lambda.Function(this, "Handler", {
      runtime: lambda.Runtime.NODEJS_22_X,
      handler: "index.handler",
      code: lambda.Code.fromInline("exports.handler = async () => {};"),
    });

    new logs.LogGroup(this, "HandlerLogGroup", {
      logGroupName: `/aws/lambda/${fn.functionName}`,
      retention: logs.RetentionDays.TWO_WEEKS,
    });

    // BUG: SourceArn is present (so the OLD "EXISTS" rule passed this),
    // but it's a hardcoded literal ARN for a totally unrelated bucket --
    // never a reference to `bucket` at all.
    new lambda.CfnPermission(this, "AllowS3Invoke", {
      action: "lambda:InvokeFunction",
      functionName: fn.functionName,
      principal: "s3.amazonaws.com",
      sourceArn: "arn:aws:s3:::some-totally-unrelated-bucket",
    });

    bucket.addEventNotification(
      s3.EventType.OBJECT_CREATED_PUT,
      new UnscopedLambdaDestination(fn),
    );
  }
}
TS

bash tests/static_tiers.sh
