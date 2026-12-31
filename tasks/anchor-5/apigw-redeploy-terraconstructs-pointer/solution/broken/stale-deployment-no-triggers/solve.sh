#!/usr/bin/env bash
# Negative fixture for `stale-deployment-no-triggers` (specs/apigw-redeploy.yaml)
# on terraconstructs: RestApi with `deploy: false` and a provider-level
# aws_api_gateway_deployment with no `triggers`, so Terraform never replaces it
# and GET /status reaches the stage only if something outside the
# configuration creates a new deployment. depends_on names every method and
# integration, isolating this from deployment-missing-integration-dependency. Caught at
# tier 1 by deployment-has-redeploy-mechanism.
#
# A trial making this mistake makes it at step 01 too, so
# steps/01-initial-deploy/solve.sh is its step-01 form. STEP=01 writes
# revision 1 only.
set -euo pipefail

STEP="${STEP:-}"
mkdir -p lib

head_ts() {
  cat <<'TS'
import { Construct } from "constructs";
import { Lazy, TerraformOutput, TerraformResource } from "cdktn";
import { AwsStack, AwsStackProps } from "terraconstructs/lib/aws";
import { compute } from "terraconstructs/lib/aws";
import { apiGatewayDeployment, apiGatewayStage } from "@cdktn/provider-aws";

export class ScenarioStack extends AwsStack {
  constructor(scope: Construct, id: string, props: AwsStackProps) {
    super(scope, id, props);

    const api = new compute.RestApi(this, "RedeployApi", {
      restApiName: "greeting-service-api",
      deploy: false,
    });

    const helloFn = new compute.LambdaFunction(this, "HelloFn", {
      runtime: compute.Runtime.NODEJS_20_X,
      handler: "index.handler",
      code: compute.Code.fromInline(
        "exports.handler = async () => ({ statusCode: 200, body: 'hello' });",
      ),
    });
    const versionFn = new compute.LambdaFunction(this, "VersionFn", {
      runtime: compute.Runtime.NODEJS_20_X,
      handler: "index.handler",
      code: compute.Code.fromInline(
        "exports.handler = async () => ({ statusCode: 200, body: JSON.stringify({ version: '1.0.0' }) });",
      ),
    });

    api.root.addResource("hello").addMethod("GET", new compute.LambdaIntegration(helloFn));
    api.root.addResource("version").addMethod("GET", new compute.LambdaIntegration(versionFn));
TS
}

status_ts() {
  cat <<'TS'

    api.root.addResource("status").addMethod(
      "GET",
      new compute.MockIntegration({
        requestTemplates: { "application/json": '{"statusCode": 200}' },
        passthroughBehavior: compute.PassthroughBehavior.NEVER,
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
TS
}

tail_ts() {
  cat <<'TS'

    // BUG: nothing on the deployment changes when a route is added.
    const deployment = new apiGatewayDeployment.ApiGatewayDeployment(this, "Deployment", {
      restApiId: api.restApiId,
      lifecycle: { createBeforeDestroy: true },
    });
    // Each method's integration is created at synthesis, so the edge to it is
    // read then: AWS refuses a deployment of a method with no integration.
    deployment.addOverride("depends_on", Lazy.anyValue({
      produce: () => this.node.findAll()
        .map((c) => c as TerraformResource)
        .filter((r) => r.terraformResourceType === "aws_api_gateway_method" ||
          r.terraformResourceType === "aws_api_gateway_integration")
        .map((r) => `${r.terraformResourceType}.${r.friendlyUniqueId}`),
    }));
    const stage = new apiGatewayStage.ApiGatewayStage(this, "ProdStage", {
      restApiId: api.restApiId,
      stageName: "prod",
      deploymentId: deployment.id,
    });

    new TerraformOutput(this, "api_url", { value: `${stage.invokeUrl}/` });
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
