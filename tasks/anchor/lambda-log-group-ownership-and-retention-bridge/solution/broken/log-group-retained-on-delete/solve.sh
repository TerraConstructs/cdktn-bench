#!/usr/bin/env bash
# Negative fixture -- HAND-AUTHORED (SCHEMA.md, "The bridge arm").
# lib/scenario-stack.ts is the awscdk arm's fixture byte for byte:
# `removalPolicy` is left at the construct's default, which keeps the group. Caught
# at tier 0: the resource's `lifecycle.destroy = false` projects to DeletionPolicy
# Retain.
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

    const logGroup = new logs.LogGroup(this, "EventProcessorLogGroup", {
      logGroupName: `/aws/lambda/${functionName}`,
      retention: logs.RetentionDays.ONE_MONTH,
      // removalPolicy deliberately omitted -- defaults to RemovalPolicy.Retain.
    });

    new lambda.Function(this, "EventProcessor", {
      functionName,
      runtime: lambda.Runtime.NODEJS_20_X,
      handler: "index.handler",
      code: lambda.Code.fromInline(
        "exports.handler = async (event) => ({ statusCode: 200, body: JSON.stringify(event) });",
      ),
      logGroup,
    });
  }
}
TS

bash tests/static_tiers.sh
