#!/usr/bin/env bash
# Deliberately-BAD solution -- HAND-AUTHORED (SCHEMA.md, "The bridge arm").
# lib/scenario-stack.ts is the awscdk arm's alternate reference of the same name
# byte for byte: the principal is the bootstrap CloudFormation execution role,
# which deploys the stack there and never does here. Must score 0.0 at tier 1.
set -euo pipefail

mkdir -p lib
cat > lib/scenario-stack.ts <<'SRC'
import * as cdk from "aws-cdk-lib";
import { Construct } from "constructs";
import * as iam from "aws-cdk-lib/aws-iam";
import * as s3 from "aws-cdk-lib/aws-s3";

export class ScenarioStack extends cdk.Stack {
  constructor(scope: Construct, id: string, props?: cdk.StackProps) {
    super(scope, id, props);

    const deployer = iam.Role.fromRoleName(
      this,
      "Deployer",
      `cdk-hnb659fds-cfn-exec-role-${cdk.Aws.ACCOUNT_ID}-${cdk.Aws.REGION}`,
    );

    const bucket = new s3.Bucket(this, "ReleaseArtifacts");

    bucket.addToResourcePolicy(
      new iam.PolicyStatement({
        sid: "PipelineOnly",
        effect: iam.Effect.ALLOW,
        principals: [new iam.ArnPrincipal(deployer.roleArn)],
        actions: ["s3:GetObject", "s3:PutObject", "s3:DeleteObject", "s3:ListBucket"],
        resources: [bucket.bucketArn, bucket.arnForObjects("*")],
      }),
    );
  }
}
SRC

bash tests/static_tiers.sh
