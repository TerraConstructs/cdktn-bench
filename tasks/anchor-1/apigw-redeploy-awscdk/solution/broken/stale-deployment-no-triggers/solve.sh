#!/usr/bin/env bash
# Negative fixture for `stale-deployment-no-triggers` (specs/apigw-redeploy.yaml)
# on awscdk: the deployment is an L1 CfnDeployment with a fixed logical id, so
# CloudFormation never replaces it and GET /status reaches the stage only if
# something outside the stack creates a new deployment. DependsOn names every
# method, isolating this from deployment-missing-integration-dependency.
# Caught at tier 1 by deployment-has-redeploy-mechanism.
#
# A trial making this mistake makes it at step 01 too, so
# steps/01-initial-deploy/solve.sh is its step-01 form. STEP=01 writes
# revision 1 only.
set -euo pipefail

STEP="${STEP:-}"
mkdir -p lib

head_ts() {
  cat <<'TS'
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

    const methods: apigateway.Method[] = [
      api.root.addResource("hello").addMethod("GET", new apigateway.LambdaIntegration(helloFn)),
      api.root.addResource("version").addMethod("GET", new apigateway.LambdaIntegration(versionFn)),
    ];
TS
}

status_ts() {
  cat <<'TS'

    methods.push(
      api.root.addResource("status").addMethod(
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
      ),
    );
TS
}

tail_ts() {
  cat <<'TS'

    // BUG: a fixed logical id and no hash anywhere on the deployment.
    const deployment = new apigateway.CfnDeployment(this, "Deployment", {
      restApiId: api.restApiId,
    });
    for (const m of methods) {
      deployment.addDependency(m.node.defaultChild as cdk.CfnResource);
    }
    new apigateway.CfnStage(this, "ProdStage", {
      restApiId: api.restApiId,
      stageName: "prod",
      deploymentId: deployment.ref,
    });

    new cdk.CfnOutput(this, "ApiUrl", {
      value: `https://${api.restApiId}.execute-api.${this.region}.${this.urlSuffix}/prod/`,
    });
  }
}
TS
}

if [ "$STEP" = "01" ]; then
  { head_ts; tail_ts; } > lib/scenario-stack.ts
else
  { head_ts; status_ts; tail_ts; } > lib/scenario-stack.ts
fi

bash tests/static_tiers.sh
