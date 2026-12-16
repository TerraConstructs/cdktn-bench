#!/usr/bin/env bash
# Alternate reference solution -- HAND-AUTHORED. The four controls written as
# L1 resources whose bucket id, bucket ARN and key ARN are routed through cdktn
# `TerraformLocal`s, so the synthesized cdk.tf.json carries a `locals` block
# and every graded argument is a `${local.*}` reference -- this arm's spelling
# of hcl_raw's `reference-alt-locals-hoist`. Plan JSON carries no `locals`;
# the verifier reads them from the synthesized cdk.tf.json
# (`oracle.hcl_merge_arms`). Must score 1.0.
set -euo pipefail

mkdir -p lib
cat > lib/scenario-stack.ts <<'TS'
import { Construct } from "constructs";
import { TerraformLocal } from "cdktn";
import { AwsStack, AwsStackProps } from "terraconstructs/lib/aws";
import {
  kmsKey,
  s3Bucket,
  s3BucketPolicy,
  s3BucketPublicAccessBlock,
  s3BucketServerSideEncryptionConfiguration,
  s3BucketVersioning,
} from "@cdktn/provider-aws";

export class ScenarioStack extends AwsStack {
  constructor(scope: Construct, id: string, props: AwsStackProps) {
    super(scope, id, props);

    // An L1-only stack: reading `this.provider` registers the stack's AWS
    // provider, which AwsStack otherwise adds only when an L2 asks for it.
    void this.provider;

    const key = new kmsKey.KmsKey(this, "ArchiveKey", {
      description: "KMS key for document-archive bucket encryption",
      enableKeyRotation: true,
    });

    const bucket = new s3Bucket.S3Bucket(this, "DocumentArchive", {
      bucket: "cdktn-bench-document-archive",
    });

    const bucketId = new TerraformLocal(this, "bucket_id", bucket.id);
    const bucketArn = new TerraformLocal(this, "bucket_arn", bucket.arn);
    const keyArn = new TerraformLocal(this, "key_arn", key.arn);

    new s3BucketVersioning.S3BucketVersioningA(this, "Versioning", {
      bucket: bucketId.asString,
      versioningConfiguration: { status: "Enabled" },
    });

    new s3BucketServerSideEncryptionConfiguration.S3BucketServerSideEncryptionConfigurationA(
      this,
      "Encryption",
      {
        bucket: bucketId.asString,
        rule: [
          {
            applyServerSideEncryptionByDefault: {
              sseAlgorithm: "aws:kms",
              kmsMasterKeyId: keyArn.asString,
            },
          },
        ],
      },
    );

    new s3BucketPublicAccessBlock.S3BucketPublicAccessBlock(this, "PublicAccessBlock", {
      bucket: bucketId.asString,
      blockPublicAcls: true,
      blockPublicPolicy: true,
      ignorePublicAcls: true,
      restrictPublicBuckets: true,
    });

    new s3BucketPolicy.S3BucketPolicy(this, "DenyInsecureTransport", {
      bucket: bucketId.asString,
      policy: JSON.stringify({
        Version: "2012-10-17",
        Statement: [
          {
            Sid: "DenyInsecureTransport",
            Effect: "Deny",
            Principal: "*",
            Action: "s3:*",
            Resource: [bucketArn.asString, `${bucketArn.asString}/*`],
            Condition: { Bool: { "aws:SecureTransport": "false" } },
          },
        ],
      }),
    });
  }
}
TS

bash tests/static_tiers.sh
