#!/usr/bin/env bash
# Negative fixture -- HAND-AUTHORED (SCHEMA.md, "The bridge arm").
# lib/scenario-stack.ts is the awscdk arm's fixture byte for byte:
# the index's sort key `createdAt` has no attribute definition. Caught at tier 1:
# a key without a definition (rule 3 of oracles/rego-cfn/<spec id>/policy.rego).
set -euo pipefail

mkdir -p lib
cat > lib/scenario-stack.ts <<'TS'
import * as cdk from "aws-cdk-lib";
import { Construct } from "constructs";
import * as dynamodb from "aws-cdk-lib/aws-dynamodb";

export class ScenarioStack extends cdk.Stack {
  constructor(scope: Construct, id: string, props?: cdk.StackProps) {
    super(scope, id, props);

    const table = new dynamodb.Table(this, "OrdersTable", {
      partitionKey: { name: "orderId", type: dynamodb.AttributeType.STRING },
    });

    table.addGlobalSecondaryIndex({
      indexName: "byCustomer",
      partitionKey: { name: "customerId", type: dynamodb.AttributeType.STRING },
      sortKey: { name: "createdAt", type: dynamodb.AttributeType.STRING },
      projectionType: dynamodb.ProjectionType.INCLUDE,
      nonKeyAttributes: ["status", "totalAmount"],
    });

    // Deliberate mistake: the synthesized attribute-definition set is
    // overridden to drop `createdAt`, which the byCustomer index still
    // uses as its RANGE key. DynamoDB requires every key attribute to
    // have a matching definition; CloudFormation rejects this at deploy
    // time, and `terraform plan` rejects the identical HCL outright.
    const cfnTable = table.node.defaultChild as dynamodb.CfnTable;
    cfnTable.addPropertyOverride("AttributeDefinitions", [
      { AttributeName: "orderId", AttributeType: "S" },
      { AttributeName: "customerId", AttributeType: "S" },
    ]);
  }
}
TS

bash tests/static_tiers.sh
