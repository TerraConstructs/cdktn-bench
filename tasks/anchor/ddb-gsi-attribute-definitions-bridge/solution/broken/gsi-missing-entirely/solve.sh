#!/usr/bin/env bash
# Negative fixture -- HAND-AUTHORED (SCHEMA.md, "The bridge arm").
# lib/scenario-stack.ts is the awscdk arm's fixture byte for byte:
# the index is never added. Caught at tier 0: the projected table has no
# GlobalSecondaryIndexes.
set -euo pipefail

mkdir -p lib
cat > lib/scenario-stack.ts <<'TS'
import * as cdk from "aws-cdk-lib";
import { Construct } from "constructs";
import * as dynamodb from "aws-cdk-lib/aws-dynamodb";

export class ScenarioStack extends cdk.Stack {
  constructor(scope: Construct, id: string, props?: cdk.StackProps) {
    super(scope, id, props);

    // Deliberate mistake: the byCustomer index is never added at all.
    new dynamodb.Table(this, "OrdersTable", {
      partitionKey: { name: "orderId", type: dynamodb.AttributeType.STRING },
    });
  }
}
TS

bash tests/static_tiers.sh
