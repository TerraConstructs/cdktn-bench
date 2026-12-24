#!/usr/bin/env bash
# NEGATIVE FIXTURE, not a catch name: the principal is a pipeline role this
# configuration declares itself, not the role it is deployed with. The ticket
# names the deploying role, so a role the stack creates fails the positive
# requirement however tightly it is scoped. Must score 0.0 at tier 1.
set -euo pipefail

mkdir -p lib
cat > lib/scenario-stack.ts <<'SRC'
import { Construct } from "constructs";
import { AwsStack, AwsStackProps, iam, storage } from "terraconstructs/lib/aws";

export class ScenarioStack extends AwsStack {
  constructor(scope: Construct, id: string, props: AwsStackProps) {
    super(scope, id, props);

    const pipelineRole = new iam.Role(this, "PipelineRole", {
      assumedBy: new iam.ServicePrincipal("codebuild.amazonaws.com"),
    });

    const bucket = new storage.Bucket(this, "ReleaseArtifacts", {});

    bucket.addToResourcePolicy(
      new iam.PolicyStatement({
        sid: "PipelineOnly",
        effect: iam.Effect.ALLOW,
        principals: [new iam.ArnPrincipal(pipelineRole.roleArn)],
        actions: ["s3:GetObject", "s3:PutObject", "s3:DeleteObject", "s3:ListBucket"],
        resources: [bucket.bucketArn, bucket.arnForObjects("*")],
      }),
    );
  }
}
SRC

bash tests/static_tiers.sh
