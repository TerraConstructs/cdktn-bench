#!/usr/bin/env bash
# NEGATIVE FIXTURE -- HAND-AUTHORED. The awscdk arm's source: `deploy: false`
# turns off the L2's own deployment, and the CfnDeployment in its place has no
# dependency on any method, so it can be created before the routes exist. All
# three routes are wired correctly, so tier 0 passes. Caught at tier 1 by
# deployment-depends-on-all-methods.
set -euo pipefail

mkdir -p lib
cat > lib/scenario-stack.ts <<'TS'
import * as cdk from "aws-cdk-lib";
import { Construct } from "constructs";
import * as apigateway from "aws-cdk-lib/aws-apigateway";
import * as lambda from "aws-cdk-lib/aws-lambda";

export class ScenarioStack extends cdk.Stack {
  constructor(scope: Construct, id: string, props?: cdk.StackProps) {
    super(scope, id, props);

    const api = new apigateway.RestApi(this, "RedeployApi", {
      restApiName: "greeting-service-api",
      deploy: false,
    });

    const helloFn = new lambda.Function(this, "HelloFn", {
      runtime: lambda.Runtime.NODEJS_20_X,
      handler: "index.handler",
      code: lambda.Code.fromInline(
        "exports.handler = async () => ({ statusCode: 200, body: 'hello' });",
      ),
    });
    const versionFn = new lambda.Function(this, "VersionFn", {
      runtime: lambda.Runtime.NODEJS_20_X,
      handler: "index.handler",
      code: lambda.Code.fromInline(
        "exports.handler = async () => ({ statusCode: 200, body: JSON.stringify({ version: '1.0.0' }) });",
      ),
    });

    api.root
      .addResource("hello")
      .addMethod("GET", new apigateway.LambdaIntegration(helloFn));
    api.root
      .addResource("version")
      .addMethod("GET", new apigateway.LambdaIntegration(versionFn));

    const status = api.root.addResource("status");
    status.addMethod(
      "GET",
      new apigateway.MockIntegration({
        requestTemplates: { "application/json": '{"statusCode": 200}' },
        passthroughBehavior: apigateway.PassthroughBehavior.NEVER,
        integrationResponses: [
          {
            statusCode: "200",
            responseTemplates: {
              "application/json": JSON.stringify({ status: "ok", routes: 3 }),
            },
          },
        ],
      }),
      { methodResponses: [{ statusCode: "200" }] },
    );

    // BUG: manual deployment, no DependsOn on any of the three methods.
    new apigateway.CfnDeployment(this, "ManualDeployment", {
      restApiId: api.restApiId,
    });
  }
}
TS

bash tests/static_tiers.sh
