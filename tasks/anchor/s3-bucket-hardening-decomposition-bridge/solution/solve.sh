#!/usr/bin/env bash
# Reference solution -- HAND-AUTHORED (SCHEMA.md, "The bridge arm").
# lib/scenario-stack.ts is the awscdk arm's fixture byte for byte:
# the hardened bucket. Every
# setting is a property of the one bucket or is attached by the construct, so the
# Terraform backend changes nothing the author writes.
set -euo pipefail

mkdir -p lib
cat > lib/scenario-stack.ts <<'TS'
import * as cdk from "aws-cdk-lib";
import { Construct } from "constructs";
import * as s3 from "aws-cdk-lib/aws-s3";
import * as kms from "aws-cdk-lib/aws-kms";

export class ScenarioStack extends cdk.Stack {
  constructor(scope: Construct, id: string, props?: cdk.StackProps) {
    super(scope, id, props);

    const key = new kms.Key(this, "DocumentArchiveKey", {
      enableKeyRotation: true,
    });

    new s3.Bucket(this, "DocumentArchive", {
      versioned: true,
      encryption: s3.BucketEncryption.KMS,
      encryptionKey: key,
      enforceSSL: true,
      blockPublicAccess: s3.BlockPublicAccess.BLOCK_ALL,
    });
  }
}
TS

bash tests/static_tiers.sh
