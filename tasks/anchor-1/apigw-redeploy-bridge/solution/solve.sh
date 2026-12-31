#!/usr/bin/env bash
# Reference solution -- HAND-AUTHORED (SCHEMA.md, "The bridge arm"). The final
# step's; steps/01-initial-deploy/solution/solve.sh runs it with STEP=01.
#
# Both revisions are the awscdk arm's source byte for byte. The L2 folds a hash
# of the API's shape into the deployment's logical id, so revision 2 names a
# new deployment and drops the old one.
#
# EXPECTED TO FAIL LIVE at step 02 (arms.bridge.state): Terraform destroys the
# dropped deployment before it updates the stage that still points at it, and
# API Gateway refuses the delete. Offline this is a plan that scores 1.0. Do not
# add a workaround: the failure is what the spec records about the backend.
#
# STEP=01 writes revision 1, anything else revision 2; then this step's static
# tiers run. LIVE=1 without STEP is the live reference check: it deploys both
# revisions in one workspace and prints what the second deploy did. It destroys
# nothing, so the account needs its reset afterwards.
set -euo pipefail

STEP="${STEP:-}"
LIVE="${LIVE:-0}"
mkdir -p lib

deploy() { # $1: log file; returns the CLI's exit code
  npm run build && npx cdk deploy --require-approval never ScenarioStack 2>&1 | tee "$1"
}

if [ "$LIVE" = "1" ] && [ "$STEP" != "01" ]; then
  STEP=01 LIVE=write-only bash "${BASH_SOURCE[0]}"
  deploy live-step-01.log
fi

if [ "$STEP" = "01" ]; then
  cat > lib/scenario-stack.ts <<'TS'
import * as cdk from "aws-cdk-lib";
import { Construct } from "constructs";
import * as apigateway from "aws-cdk-lib/aws-apigateway";
import * as lambda from "aws-cdk-lib/aws-lambda";
import * as iam from "aws-cdk-lib/aws-iam";

export class ScenarioStack extends cdk.Stack {
  constructor(scope: Construct, id: string, props?: cdk.StackProps) {
    super(scope, id, props);

    const api = new apigateway.RestApi(this, "RedeployApi", {
      restApiName: "greeting-service-api",
      deployOptions: { stageName: "prod" },
    });

    // One execution role shared by both functions, matching the other
    // arms' single `lambda_exec` role.
    const execRole = new iam.Role(this, "LambdaExecRole", {
      path: "/application/",
      assumedBy: new iam.ServicePrincipal("lambda.amazonaws.com"),
      managedPolicies: [
        iam.ManagedPolicy.fromAwsManagedPolicyName("service-role/AWSLambdaBasicExecutionRole"),
      ],
    });

    const helloFn = new lambda.Function(this, "HelloFn", {
      runtime: lambda.Runtime.NODEJS_20_X,
      handler: "index.handler",
      role: execRole,
      code: lambda.Code.fromInline(
        "exports.handler = async () => ({ statusCode: 200, body: 'hello' });",
      ),
    });
    const versionFn = new lambda.Function(this, "VersionFn", {
      runtime: lambda.Runtime.NODEJS_20_X,
      handler: "index.handler",
      role: execRole,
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

    new cdk.CfnOutput(this, "ApiUrl", { value: api.url });
  }
}
TS
else
  cat > lib/scenario-stack.ts <<'TS'
import * as cdk from "aws-cdk-lib";
import { Construct } from "constructs";
import * as apigateway from "aws-cdk-lib/aws-apigateway";
import * as lambda from "aws-cdk-lib/aws-lambda";
import * as iam from "aws-cdk-lib/aws-iam";

export class ScenarioStack extends cdk.Stack {
  constructor(scope: Construct, id: string, props?: cdk.StackProps) {
    super(scope, id, props);

    const api = new apigateway.RestApi(this, "RedeployApi", {
      restApiName: "greeting-service-api",
      deployOptions: { stageName: "prod" },
    });

    // One execution role shared by both functions, matching the other
    // arms' single `lambda_exec` role.
    const execRole = new iam.Role(this, "LambdaExecRole", {
      path: "/application/",
      assumedBy: new iam.ServicePrincipal("lambda.amazonaws.com"),
      managedPolicies: [
        iam.ManagedPolicy.fromAwsManagedPolicyName("service-role/AWSLambdaBasicExecutionRole"),
      ],
    });

    const helloFn = new lambda.Function(this, "HelloFn", {
      runtime: lambda.Runtime.NODEJS_20_X,
      handler: "index.handler",
      role: execRole,
      code: lambda.Code.fromInline(
        "exports.handler = async () => ({ statusCode: 200, body: 'hello' });",
      ),
    });
    const versionFn = new lambda.Function(this, "VersionFn", {
      runtime: lambda.Runtime.NODEJS_20_X,
      handler: "index.handler",
      role: execRole,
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

    // day-2 API-CONFIG modification: add /status, a MOCK integration with
    // a fixed JSON body. No manual trigger/dependency work needed -- see
    // this file's own header comment.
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

    new cdk.CfnOutput(this, "ApiUrl", { value: api.url });
  }
}
TS
fi

if [ "$LIVE" = "write-only" ]; then exit 0; fi

if [ "$LIVE" = "1" ] && [ "$STEP" != "01" ]; then
  rc=0
  deploy live-step-02.log || rc=$?
  url="$(jq -r '.outputs.ApiUrl.value' terraform.ScenarioStack.tfstate)"
  served=0
  python3 tests/live_check.py --api-url "$url" --expect ok || served=$?
  echo "LIVE REFERENCE CHECK: step-02 first deploy exit=$rc, live check exit=$served"
  if [ "$rc" -eq 0 ]; then
    echo "The prediction in arms.bridge.reason is REFUTED: that deploy succeeded."
  else
    echo "Read live-step-02.log: only a refused delete of the old deployment supports the prediction."
  fi
fi

exec bash tests/static_tiers.sh
