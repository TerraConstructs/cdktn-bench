#!/usr/bin/env bash
# Negative fixture for the live catch `route-count-wrong`
# (specs/apigw-openapi.yaml): the reference's three routes plus a fourth, fully
# wired DELETE /widgets/{id} -- its own function, proxy integration and invoke
# permission, covered by the deployment's dependency edge. Every static tier
# passes it as it passes the reference; the gating live check fails it on the
# deployed stage's route set. The marker below is printed only after the
# artifact shows the four methods.
set -euo pipefail

mkdir -p lib
cat > lib/scenario-stack.ts <<'TS'
import { Construct } from "constructs";
import { AwsStack, AwsStackProps } from "terraconstructs/lib/aws";
import { compute } from "terraconstructs/lib/aws";

export class ScenarioStack extends AwsStack {
  constructor(scope: Construct, id: string, props: AwsStackProps) {
    super(scope, id, props);

    const api = new compute.RestApi(this, "WidgetsApi", {
      restApiName: "widgets-api",
    });

    const listWidgetsFn = new compute.LambdaFunction(this, "ListWidgetsFn", {
      runtime: compute.Runtime.NODEJS_20_X,
      handler: "index.handler",
      code: compute.Code.fromInline(
        "exports.handler = async () => ({ statusCode: 200, body: 'list' });",
      ),
    });
    const createWidgetFn = new compute.LambdaFunction(this, "CreateWidgetFn", {
      runtime: compute.Runtime.NODEJS_20_X,
      handler: "index.handler",
      code: compute.Code.fromInline(
        "exports.handler = async () => ({ statusCode: 201, body: 'created' });",
      ),
    });
    const getWidgetFn = new compute.LambdaFunction(this, "GetWidgetFn", {
      runtime: compute.Runtime.NODEJS_20_X,
      handler: "index.handler",
      code: compute.Code.fromInline(
        "exports.handler = async () => ({ statusCode: 200, body: 'get' });",
      ),
    });
    // BUG: not part of the seeded design note -- exists only to push the
    // total method count to 4, violating route-count-correct.
    const deleteWidgetFn = new compute.LambdaFunction(this, "DeleteWidgetFn", {
      runtime: compute.Runtime.NODEJS_20_X,
      handler: "index.handler",
      code: compute.Code.fromInline(
        "exports.handler = async () => ({ statusCode: 204, body: '' });",
      ),
    });

    // GET /widgets, POST /widgets
    const widgets = api.root.addResource("widgets");
    widgets.addMethod("GET", new compute.LambdaIntegration(listWidgetsFn));
    widgets.addMethod("POST", new compute.LambdaIntegration(createWidgetFn));

    // GET /widgets/{id}, and the extra, unrequested DELETE /widgets/{id}
    const widget = widgets.addResource("{id}");
    widget.addMethod("GET", new compute.LambdaIntegration(getWidgetFn));
    widget.addMethod("DELETE", new compute.LambdaIntegration(deleteWidgetFn));
  }
}
TS

bash tests/static_tiers.sh

# Every static tier passes this file. The extra operation shows only as a
# fourth method in the artifact, and the live check reads it off the stage.
methods="$(jq -r '[.planned_values.root_module.resources[] | select(.type=="aws_api_gateway_method") | .values.http_method] | sort | join(",")' cdktf.out/stacks/widgets-api/plan.json)"
if [ "$methods" = "DELETE,GET,GET,POST" ]; then
  echo "CDKTN_BENCH_LIVE_ONLY_CONFIRMED: four methods ($methods) where the design note lists three; the deployed stage would serve DELETE as an extra route."
fi
