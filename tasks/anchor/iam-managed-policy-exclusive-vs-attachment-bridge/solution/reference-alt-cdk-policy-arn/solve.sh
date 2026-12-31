#!/usr/bin/env bash
# Alternate reference solution -- HAND-AUTHORED (SCHEMA.md, "The bridge arm").
# lib/scenario-stack.ts is the awscdk arm's fixture byte for byte:
# the AWS managed policy is imported by its literal ARN. The oracle
# accepts that beside the partition-templated form, so it scores 1.0.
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

    // AWS-managed policy: imported by its LITERAL ARN (a fully-qualified
    // string, partition included) rather than by name -- a different,
    // equally first-class aws-cdk-lib import method. Still an IMPORTED
    // reference, never a resource this stack creates; addManagedPolicy()
    // renders it straight into each role's own ManagedPolicyArns list --
    // additive, CloudFormation's only attachment surface.
    const s3ReadOnly = iam.ManagedPolicy.fromManagedPolicyArn(
      this,
      "S3ReadOnlyImport",
      "arn:aws:iam::aws:policy/AmazonS3ReadOnlyAccess",
    );
    batchRunner.addManagedPolicy(s3ReadOnly);
    reportWriter.addManagedPolicy(s3ReadOnly);

    // Team-defined policy: a REAL AWS::IAM::ManagedPolicy resource this
    // stack creates, attached to BOTH roles (each role's ManagedPolicyArns
    // gets a Ref entry pointing at it). cloudwatch:PutMetricData has no
    // resource-level ARN in IAM's policy grammar, so Resource = "*" is the
    // correct, necessary form for this specific action.
    const teamMetricsPolicy = new iam.ManagedPolicy(this, "TeamMetricsPolicy", {
      statements: [
        new iam.PolicyStatement({
          actions: ["cloudwatch:PutMetricData"],
          resources: ["*"],
        }),
      ],
    });
    batchRunner.addManagedPolicy(teamMetricsPolicy);
    reportWriter.addManagedPolicy(teamMetricsPolicy);
  }
}
TS

bash tests/static_tiers.sh
