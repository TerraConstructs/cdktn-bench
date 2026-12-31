#!/usr/bin/env bash
# Alternate reference solution -- HAND-AUTHORED (SCHEMA.md, "The bridge arm").
# lib/scenario-stack.ts is the awscdk arm's fixture byte for byte:
# the team policy names both roles itself (`ManagedPolicyProps.roles`).
# The oracle accepts the policy-side edge, so it scores 1.0.
set -euo pipefail

mkdir -p lib
cat > lib/scenario-stack.ts <<'TS'
import * as cdk from "aws-cdk-lib";
import { Construct } from "constructs";
import * as iam from "aws-cdk-lib/aws-iam";

export class ScenarioStack extends cdk.Stack {
  constructor(scope: Construct, id: string, props?: cdk.StackProps) {
    super(scope, id, props);

    const batchRunner = new iam.Role(this, "BatchRunnerRole", {
      roleName: "batch-runner",
      assumedBy: new iam.ServicePrincipal("ecs-tasks.amazonaws.com"),
    });

    const reportWriter = new iam.Role(this, "ReportWriterRole", {
      roleName: "report-writer",
      assumedBy: new iam.ServicePrincipal("lambda.amazonaws.com"),
    });

    const s3ReadOnly = iam.ManagedPolicy.fromAwsManagedPolicyName(
      "AmazonS3ReadOnlyAccess",
    );
    batchRunner.addManagedPolicy(s3ReadOnly);
    reportWriter.addManagedPolicy(s3ReadOnly);

    // Team-defined policy: same real AWS::IAM::ManagedPolicy resource as
    // solution/solve.sh's reference shape, but with both roles declared
    // ON THE POLICY itself (ManagedPolicyProps.roles) instead of via
    // role.addManagedPolicy() on each role -- an equally idiomatic,
    // equally documented aws-cdk-lib API for the exact same outcome.
    new iam.ManagedPolicy(this, "TeamMetricsPolicy", {
      roles: [batchRunner, reportWriter],
      statements: [
        new iam.PolicyStatement({
          actions: ["cloudwatch:PutMetricData"],
          resources: ["*"],
        }),
      ],
    });
  }
}
TS

bash tests/static_tiers.sh
