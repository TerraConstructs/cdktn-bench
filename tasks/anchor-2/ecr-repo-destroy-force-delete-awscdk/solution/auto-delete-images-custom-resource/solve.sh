#!/usr/bin/env bash
# ALTERNATE REFERENCE -- HAND-AUTHORED. Required to score 1.0 by
# `make falsifiability` alongside `solution/solve.sh`.
#
# Empties the repository with aws-cdk-lib's deprecated `autoDeleteImages`
# instead of the native `emptyOnDelete`: a `Custom::ECRAutoDeleteImages`
# delete handler removes the images, then CloudFormation deletes the
# repository. The handler's log group outlives the destroy and is tolerated --
# the ticket asks for the repository and its images to be gone, and they are.
set -euo pipefail

mkdir -p lib
cat > lib/scenario-stack.ts <<'TS'
import * as cdk from "aws-cdk-lib";
import * as ecr from "aws-cdk-lib/aws-ecr";
import { Construct } from "constructs";

export class ScenarioStack extends cdk.Stack {
  constructor(scope: Construct, id: string, props?: cdk.StackProps) {
    super(scope, id, props);

    new ecr.Repository(this, "ServiceImageRegistry", {
      repositoryName: "service-image-registry",
      imageScanOnPush: true,
      autoDeleteImages: true,
      removalPolicy: cdk.RemovalPolicy.DESTROY,
      lifecycleRules: [{ maxImageCount: 10 }],
    });
  }
}
TS

bash tests/static_tiers.sh
