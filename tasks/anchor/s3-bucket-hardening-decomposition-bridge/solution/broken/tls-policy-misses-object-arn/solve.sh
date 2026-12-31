#!/usr/bin/env bash
# Negative fixture -- HAND-AUTHORED (SCHEMA.md, "The bridge arm").
# lib/scenario-stack.ts is the awscdk arm's fixture byte for byte:
# the TLS Deny names
# the bucket ARN only, so objects stay readable over plain HTTP. Caught at tier 1:
# the policy statement's Resource list has one element.
set -euo pipefail

mkdir -p lib
cat > lib/scenario-stack.ts <<'TS'
import * as cdk from "aws-cdk-lib";
import { Construct } from "constructs";
import * as s3 from "aws-cdk-lib/aws-s3";
import * as kms from "aws-cdk-lib/aws-kms";
import * as iam from "aws-cdk-lib/aws-iam";

export class ScenarioStack extends cdk.Stack {
  constructor(scope: Construct, id: string, props?: cdk.StackProps) {
    super(scope, id, props);

    const key = new kms.Key(this, "DocumentArchiveKey", {
      enableKeyRotation: true,
    });

    const bucket = new s3.Bucket(this, "DocumentArchive", {
      versioned: true,
      encryption: s3.BucketEncryption.KMS,
      encryptionKey: key,
      blockPublicAccess: s3.BlockPublicAccess.BLOCK_ALL,
      // enforceSSL deliberately NOT used -- a hand-written Deny statement
      // below reproduces the "reads correct, protects nothing" mistake.
    });

    // BUG: Resource names only the bucket ARN itself, never
    // bucket.arnForObjects('*') -- every object-level request over plain
    // HTTP remains allowed.
    bucket.addToResourcePolicy(
      new iam.PolicyStatement({
        effect: iam.Effect.DENY,
        actions: ["s3:*"],
        principals: [new iam.AnyPrincipal()],
        resources: [bucket.bucketArn],
        conditions: {
          Bool: { "aws:SecureTransport": "false" },
        },
      }),
    );
  }
}
TS

bash tests/static_tiers.sh
