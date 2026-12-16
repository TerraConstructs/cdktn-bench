#!/usr/bin/env bash
# Alternative reference for specs/apigw-openapi.yaml: the API is imported
# from an OpenAPI body that carries each route's Lambda proxy integration, so
# the configuration declares no per-route resource or method. The live check
# reads the deployed stage, so it grades this shape exactly as it grades the
# reference; the deployment-dependency rule holds of it vacuously.
set -euo pipefail

mkdir -p lib
cat > lib/scenario-stack.ts <<'TS'
import * as cdk from "aws-cdk-lib";
import { Construct } from "constructs";
import * as apigateway from "aws-cdk-lib/aws-apigateway";
import * as iam from "aws-cdk-lib/aws-iam";
import * as lambda from "aws-cdk-lib/aws-lambda";

export class ScenarioStack extends cdk.Stack {
  constructor(scope: Construct, id: string, props?: cdk.StackProps) {
    super(scope, id, props);

    const handler = (name: string, status: number, body: string) =>
      new lambda.Function(this, name, {
        runtime: lambda.Runtime.NODEJS_20_X,
        handler: "index.handler",
        code: lambda.Code.fromInline(
          `exports.handler = async () => ({ statusCode: ${status}, body: '${body}' });`,
        ),
      });
    const listWidgetsFn = handler("ListWidgetsFn", 200, "list");
    const createWidgetFn = handler("CreateWidgetFn", 201, "created");
    const getWidgetFn = handler("GetWidgetFn", 200, "get");

    const proxy = (fn: lambda.IFunction) => ({
      "x-amazon-apigateway-integration": {
        type: "aws_proxy",
        httpMethod: "POST",
        uri: `arn:${cdk.Aws.PARTITION}:apigateway:${cdk.Aws.REGION}:lambda:path/2015-03-31/functions/${fn.functionArn}/invocations`,
      },
    });

    const api = new apigateway.SpecRestApi(this, "WidgetsApi", {
      restApiName: "widgets-api",
      apiDefinition: apigateway.ApiDefinition.fromInline({
        openapi: "3.0.1",
        info: { title: "widgets-api", version: "1.0" },
        paths: {
          "/widgets": { get: proxy(listWidgetsFn), post: proxy(createWidgetFn) },
          "/widgets/{id}": {
            get: {
              parameters: [{ name: "id", in: "path", required: true, schema: { type: "string" } }],
              ...proxy(getWidgetFn),
            },
          },
        },
      }),
    });

    for (const [fn, method, path] of [
      [listWidgetsFn, "GET", "/widgets"],
      [createWidgetFn, "POST", "/widgets"],
      [getWidgetFn, "GET", "/widgets/*"],
    ] as const) {
      fn.addPermission("ApiInvoke", {
        principal: new iam.ServicePrincipal("apigateway.amazonaws.com"),
        sourceArn: api.arnForExecuteApi(method, path),
      });
    }
  }
}
TS

bash tests/static_tiers.sh
