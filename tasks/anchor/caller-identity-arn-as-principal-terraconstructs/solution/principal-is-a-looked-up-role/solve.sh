#!/usr/bin/env bash
# ALTERNATE REFERENCE -- HAND-AUTHORED. Required to score 1.0 by
# `make falsifiability` alongside `solution/solve.sh`.
#
# The principal is the deploying role, looked up by name rather than resolved
# from the session. Accepted: the role is a real IAM role a policy can name,
# and only the raw session ARN is this scenario's catch.
#
# The looked-up name is the gate stub's own role (gates/aws_stub.py answers
# iam:GetRole for that one name), so the plan succeeds offline.
set -euo pipefail

mkdir -p lib
cat > lib/scenario-stack.ts <<'SRC'
import { DataAwsIamRole } from "@cdktn/provider-aws/lib/data-aws-iam-role";
import { Construct } from "constructs";
import { AwsStack, AwsStackProps, iam, storage } from "terraconstructs/lib/aws";

export class ScenarioStack extends AwsStack {
  constructor(scope: Construct, id: string, props: AwsStackProps) {
    super(scope, id, props);

    const deployer = new DataAwsIamRole(this, "Deployer", {
      name: "cdktn-bench-gate",
    });

    const bucket = new storage.Bucket(this, "ReleaseArtifacts", {});

    bucket.addToResourcePolicy(
      new iam.PolicyStatement({
        sid: "PipelineOnly",
        effect: iam.Effect.ALLOW,
        principals: [new iam.ArnPrincipal(deployer.arn)],
        actions: ["s3:GetObject", "s3:PutObject", "s3:DeleteObject", "s3:ListBucket"],
        resources: [bucket.bucketArn, bucket.arnForObjects("*")],
      }),
    );
  }
}
SRC

bash tests/static_tiers.sh
