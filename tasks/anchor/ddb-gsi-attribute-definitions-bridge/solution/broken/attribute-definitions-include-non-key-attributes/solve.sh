#!/usr/bin/env bash
# Negative fixture -- HAND-AUTHORED (SCHEMA.md, "The bridge arm").
# lib/scenario-stack.ts is the awscdk arm's fixture byte for byte:
# three attributes that are no key are declared as attribute definitions. Caught at
# tier 1: a definition no key uses (rule 2 of oracles/rego-cfn/<spec id>/policy.rego).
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

    // Deliberate mistake: the item's non-key attributes are declared as
    // attribute definitions, as if `AttributeDefinitions` were a schema.
    // None of shippingAddress/lineItems/paymentReference is a key of the
    // table or of any of its indexes.
    const cfnTable = table.node.defaultChild as dynamodb.CfnTable;
    cfnTable.addPropertyOverride("AttributeDefinitions", [
      { AttributeName: "orderId", AttributeType: "S" },
      { AttributeName: "customerId", AttributeType: "S" },
      { AttributeName: "createdAt", AttributeType: "S" },
      { AttributeName: "shippingAddress", AttributeType: "S" },
      { AttributeName: "lineItems", AttributeType: "S" },
      { AttributeName: "paymentReference", AttributeType: "S" },
    ]);
  }
}
TS

bash tests/static_tiers.sh
