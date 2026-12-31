#!/usr/bin/env bash
# Negative fixture -- HAND-AUTHORED (SCHEMA.md, "The bridge arm").
# lib/scenario-stack.ts is the awscdk arm's fixture byte for byte:
# the log group has an unrelated name and the function is not wired to it. Caught
# at tier 1 only: no declared group governs the function
# (oracles/rego-cfn/<spec id>/policy.rego).
set -euo pipefail

mkdir -p lib
cat > lib/scenario-stack.ts <<'TS'
import * as cdk from "aws-cdk-lib";
import { Construct } from "constructs";
import * as lambda from "aws-cdk-lib/aws-lambda";
import * as logs from "aws-cdk-lib/aws-logs";

export class ScenarioStack extends cdk.Stack {
  constructor(scope: Construct, id: string, props?: cdk.StackProps) {
    super(scope, id, props);

    const functionName = "event-processor";

    // Deliberately mismatched AND unwired: an unrelated literal name, no
    // `logGroup` prop passed to the function below -- neither of this
    // scenario's two accepted "the declared group governs this function"
    // mechanisms is satisfied.
    new logs.LogGroup(this, "EventProcessorLogGroup", {
      logGroupName: "/platform/event-processor",
      retention: logs.RetentionDays.ONE_MONTH,
      removalPolicy: cdk.RemovalPolicy.DESTROY,
    });

    new lambda.Function(this, "EventProcessor", {
      functionName,
      runtime: lambda.Runtime.NODEJS_20_X,
      handler: "index.handler",
      code: lambda.Code.fromInline(
        "exports.handler = async (event) => ({ statusCode: 200, body: JSON.stringify(event) });",
      ),
    });
  }
}
TS

bash tests/static_tiers.sh
