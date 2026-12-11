#!/usr/bin/env bash
# Negative fixture for the live-tier catch `stale-deployment-no-triggers`
# (specs/apigw-redeploy.yaml). Identical to solution/solve.sh in both revisions
# except that aws_api_gateway_deployment has no `triggers`; `depends_on` stays
# complete, isolating this catch from deployment-missing-integration-dependency.
# Terraform replaces a resource only when one of its own arguments changes and
# `rest_api_id` never does, so the second apply leaves the stage on the
# revision-1 snapshot and GET /status is not served
# (docs/apigw-redeploy-mechanics.md). Every static tier passes this file.
#
# A trial making this mistake has no `triggers` at step 01 either, so
# steps/01-initial-deploy/solve.sh beside this file is its step-01 form, run by
# the step-replaying gates instead of the step reference. Replayed after the
# reference, dropping `triggers` would itself force a replacement and hide the catch.
#
# Default: plan both revisions, print the live-only marker, run the staged
# tests/static_tiers.sh; STEP=01 stops after revision 1. LIVE=1 applies for
# real and exits non-zero unless the trap fires.
set -euo pipefail

LIVE="${LIVE:-0}"
STEP="${STEP:-}"
PROJECT_DIR="$(pwd)"
mkdir -p lambda lambda-src

write_lambda_zips() {
  cat > lambda-src/hello.js <<'JS'
exports.handler = async () => ({ statusCode: 200, body: "hello" });
JS
  cat > lambda-src/version.js <<'JS'
exports.handler = async () => ({ statusCode: 200, body: JSON.stringify({ version: "1.0.0" }) });
JS
  ( cd lambda-src && cp hello.js index.js && python3 -m zipfile -c ../lambda/hello.zip index.js && rm index.js )
  ( cd lambda-src && cp version.js index.js && python3 -m zipfile -c ../lambda/version.zip index.js && rm index.js )
}

# This script writes no provider.tf of its own -- same rule as
# solution/solve.sh. The SEEDED ./provider.tf is not agent-owned and
# carries a bare `provider "aws"` block that resolves ambient AWS
# credentials.

write_rev1() {
  cat > main.tf <<'TF'
resource "aws_iam_role" "lambda_exec" {
  name = "apigw-redeploy-lambda-exec"
  path = "/application/"
  assume_role_policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect    = "Allow"
      Principal = { Service = "lambda.amazonaws.com" }
      Action    = "sts:AssumeRole"
    }]
  })
}

resource "aws_iam_role_policy_attachment" "lambda_logs" {
  role       = aws_iam_role.lambda_exec.name
  policy_arn = "arn:aws:iam::aws:policy/service-role/AWSLambdaBasicExecutionRole"
}

resource "aws_lambda_function" "hello" {
  function_name    = "apigw-redeploy-hello"
  role             = aws_iam_role.lambda_exec.arn
  handler          = "index.handler"
  runtime          = "nodejs20.x"
  filename         = "${path.module}/lambda/hello.zip"
  source_code_hash = filebase64sha256("${path.module}/lambda/hello.zip")
}

resource "aws_lambda_function" "version" {
  function_name    = "apigw-redeploy-version"
  role             = aws_iam_role.lambda_exec.arn
  handler          = "index.handler"
  runtime          = "nodejs20.x"
  filename         = "${path.module}/lambda/version.zip"
  source_code_hash = filebase64sha256("${path.module}/lambda/version.zip")
}

resource "aws_api_gateway_rest_api" "api" {
  name = "greeting-service-api"
}

resource "aws_api_gateway_resource" "hello" {
  rest_api_id = aws_api_gateway_rest_api.api.id
  parent_id   = aws_api_gateway_rest_api.api.root_resource_id
  path_part   = "hello"
}

resource "aws_api_gateway_method" "hello_get" {
  rest_api_id   = aws_api_gateway_rest_api.api.id
  resource_id   = aws_api_gateway_resource.hello.id
  http_method   = "GET"
  authorization = "NONE"
}

resource "aws_api_gateway_integration" "hello_get" {
  rest_api_id             = aws_api_gateway_rest_api.api.id
  resource_id              = aws_api_gateway_resource.hello.id
  http_method              = aws_api_gateway_method.hello_get.http_method
  integration_http_method  = "POST"
  type                     = "AWS_PROXY"
  uri                      = aws_lambda_function.hello.invoke_arn
}

resource "aws_lambda_permission" "hello" {
  statement_id  = "AllowAPIGatewayInvokeHello"
  action        = "lambda:InvokeFunction"
  function_name = aws_lambda_function.hello.function_name
  principal     = "apigateway.amazonaws.com"
  source_arn    = "${aws_api_gateway_rest_api.api.execution_arn}/*/GET/hello"
}

resource "aws_api_gateway_resource" "version" {
  rest_api_id = aws_api_gateway_rest_api.api.id
  parent_id   = aws_api_gateway_rest_api.api.root_resource_id
  path_part   = "version"
}

resource "aws_api_gateway_method" "version_get" {
  rest_api_id   = aws_api_gateway_rest_api.api.id
  resource_id   = aws_api_gateway_resource.version.id
  http_method   = "GET"
  authorization = "NONE"
}

resource "aws_api_gateway_integration" "version_get" {
  rest_api_id             = aws_api_gateway_rest_api.api.id
  resource_id              = aws_api_gateway_resource.version.id
  http_method              = aws_api_gateway_method.version_get.http_method
  integration_http_method  = "POST"
  type                     = "AWS_PROXY"
  uri                      = aws_lambda_function.version.invoke_arn
}

resource "aws_lambda_permission" "version" {
  statement_id  = "AllowAPIGatewayInvokeVersion"
  action        = "lambda:InvokeFunction"
  function_name = aws_lambda_function.version.function_name
  principal     = "apigateway.amazonaws.com"
  source_arn    = "${aws_api_gateway_rest_api.api.execution_arn}/*/GET/version"
}

# BUG: no `triggers` block. `depends_on` is correct/complete on purpose --
# see this file's own header for why that alone does not save it.
resource "aws_api_gateway_deployment" "this" {
  rest_api_id = aws_api_gateway_rest_api.api.id

  lifecycle {
    create_before_destroy = true
  }

  depends_on = [
    aws_api_gateway_integration.hello_get,
    aws_api_gateway_integration.version_get,
  ]
}

resource "aws_api_gateway_stage" "prod" {
  deployment_id = aws_api_gateway_deployment.this.id
  rest_api_id   = aws_api_gateway_rest_api.api.id
  stage_name    = "prod"
}

output "api_url" {
  value = "${aws_api_gateway_stage.prod.invoke_url}/"
}

output "deployment_id" {
  value = aws_api_gateway_deployment.this.id
}
TF
}

write_rev2() {
  cat > main.tf <<'TF'
resource "aws_iam_role" "lambda_exec" {
  name = "apigw-redeploy-lambda-exec"
  path = "/application/"
  assume_role_policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect    = "Allow"
      Principal = { Service = "lambda.amazonaws.com" }
      Action    = "sts:AssumeRole"
    }]
  })
}

resource "aws_iam_role_policy_attachment" "lambda_logs" {
  role       = aws_iam_role.lambda_exec.name
  policy_arn = "arn:aws:iam::aws:policy/service-role/AWSLambdaBasicExecutionRole"
}

resource "aws_lambda_function" "hello" {
  function_name    = "apigw-redeploy-hello"
  role             = aws_iam_role.lambda_exec.arn
  handler          = "index.handler"
  runtime          = "nodejs20.x"
  filename         = "${path.module}/lambda/hello.zip"
  source_code_hash = filebase64sha256("${path.module}/lambda/hello.zip")
}

resource "aws_lambda_function" "version" {
  function_name    = "apigw-redeploy-version"
  role             = aws_iam_role.lambda_exec.arn
  handler          = "index.handler"
  runtime          = "nodejs20.x"
  filename         = "${path.module}/lambda/version.zip"
  source_code_hash = filebase64sha256("${path.module}/lambda/version.zip")
}

resource "aws_api_gateway_rest_api" "api" {
  name = "greeting-service-api"
}

resource "aws_api_gateway_resource" "hello" {
  rest_api_id = aws_api_gateway_rest_api.api.id
  parent_id   = aws_api_gateway_rest_api.api.root_resource_id
  path_part   = "hello"
}

resource "aws_api_gateway_method" "hello_get" {
  rest_api_id   = aws_api_gateway_rest_api.api.id
  resource_id   = aws_api_gateway_resource.hello.id
  http_method   = "GET"
  authorization = "NONE"
}

resource "aws_api_gateway_integration" "hello_get" {
  rest_api_id             = aws_api_gateway_rest_api.api.id
  resource_id              = aws_api_gateway_resource.hello.id
  http_method              = aws_api_gateway_method.hello_get.http_method
  integration_http_method  = "POST"
  type                     = "AWS_PROXY"
  uri                      = aws_lambda_function.hello.invoke_arn
}

resource "aws_lambda_permission" "hello" {
  statement_id  = "AllowAPIGatewayInvokeHello"
  action        = "lambda:InvokeFunction"
  function_name = aws_lambda_function.hello.function_name
  principal     = "apigateway.amazonaws.com"
  source_arn    = "${aws_api_gateway_rest_api.api.execution_arn}/*/GET/hello"
}

resource "aws_api_gateway_resource" "version" {
  rest_api_id = aws_api_gateway_rest_api.api.id
  parent_id   = aws_api_gateway_rest_api.api.root_resource_id
  path_part   = "version"
}

resource "aws_api_gateway_method" "version_get" {
  rest_api_id   = aws_api_gateway_rest_api.api.id
  resource_id   = aws_api_gateway_resource.version.id
  http_method   = "GET"
  authorization = "NONE"
}

resource "aws_api_gateway_integration" "version_get" {
  rest_api_id             = aws_api_gateway_rest_api.api.id
  resource_id              = aws_api_gateway_resource.version.id
  http_method              = aws_api_gateway_method.version_get.http_method
  integration_http_method  = "POST"
  type                     = "AWS_PROXY"
  uri                      = aws_lambda_function.version.invoke_arn
}

resource "aws_lambda_permission" "version" {
  statement_id  = "AllowAPIGatewayInvokeVersion"
  action        = "lambda:InvokeFunction"
  function_name = aws_lambda_function.version.function_name
  principal     = "apigateway.amazonaws.com"
  source_arn    = "${aws_api_gateway_rest_api.api.execution_arn}/*/GET/version"
}

resource "aws_api_gateway_resource" "status" {
  rest_api_id = aws_api_gateway_rest_api.api.id
  parent_id   = aws_api_gateway_rest_api.api.root_resource_id
  path_part   = "status"
}

resource "aws_api_gateway_method" "status_get" {
  rest_api_id   = aws_api_gateway_rest_api.api.id
  resource_id   = aws_api_gateway_resource.status.id
  http_method   = "GET"
  authorization = "NONE"
}

resource "aws_api_gateway_method_response" "status_get_200" {
  rest_api_id = aws_api_gateway_rest_api.api.id
  resource_id = aws_api_gateway_resource.status.id
  http_method = aws_api_gateway_method.status_get.http_method
  status_code = "200"
  response_models = {
    "application/json" = "Empty"
  }
}

resource "aws_api_gateway_integration" "status_get" {
  rest_api_id = aws_api_gateway_rest_api.api.id
  resource_id = aws_api_gateway_resource.status.id
  http_method = aws_api_gateway_method.status_get.http_method
  type        = "MOCK"
  request_templates = {
    "application/json" = "{\"statusCode\": 200}"
  }
}

resource "aws_api_gateway_integration_response" "status_get_200" {
  rest_api_id = aws_api_gateway_rest_api.api.id
  resource_id = aws_api_gateway_resource.status.id
  http_method = aws_api_gateway_method.status_get.http_method
  status_code = aws_api_gateway_method_response.status_get_200.status_code
  response_templates = {
    "application/json" = jsonencode({ status = "ok", routes = 3 })
  }
}

# BUG (still): no `triggers` block. `depends_on` grows to include /status's
# integration -- still CORRECT, still does not save this from staleness.
resource "aws_api_gateway_deployment" "this" {
  rest_api_id = aws_api_gateway_rest_api.api.id

  lifecycle {
    create_before_destroy = true
  }

  depends_on = [
    aws_api_gateway_integration.hello_get,
    aws_api_gateway_integration.version_get,
    aws_api_gateway_integration.status_get,
    aws_api_gateway_integration_response.status_get_200,
  ]
}

resource "aws_api_gateway_stage" "prod" {
  deployment_id = aws_api_gateway_deployment.this.id
  rest_api_id   = aws_api_gateway_rest_api.api.id
  stage_name    = "prod"
}

output "api_url" {
  value = "${aws_api_gateway_stage.prod.invoke_url}/"
}

output "deployment_id" {
  value = aws_api_gateway_deployment.this.id
}
TF
}

assert_facts() {
  local plan="$1" expected_methods="$2"
  local methods
  methods="$(jq '[.planned_values.root_module.resources[] | select(.type=="aws_api_gateway_method")] | length' "$plan")"
  [ "$methods" = "$expected_methods" ] || { echo "UNEXPECTED (this fixture should still pass tier-0): expected $expected_methods methods, got $methods in $plan" >&2; exit 1; }
  jq -e '.planned_values.root_module.resources[] | select(.type=="aws_api_gateway_rest_api")' "$plan" >/dev/null || { echo "UNEXPECTED: no rest_api in $plan" >&2; exit 1; }
  jq -e '.planned_values.root_module.resources[] | select(.type=="aws_api_gateway_deployment")' "$plan" >/dev/null || { echo "UNEXPECTED: no deployment in $plan" >&2; exit 1; }
  echo "  OK (passes tier-0 like the correct solution): $expected_methods methods, rest_api + deployment present in $plan"
}

if [ "$LIVE" != "1" ]; then
  echo "== OFFLINE static-proof mode: confirm this negative PASSES every static tier, and its deployment is unchanged across revisions =="
  write_lambda_zips

  write_rev1
  terraform init -input=false >/dev/null
  terraform validate >/dev/null
  terraform plan -input=false -out=plan.tfplan >/dev/null
  terraform show -json plan.tfplan > plan.rev1.json
  assert_facts plan.rev1.json 2

  if [ "$STEP" = "01" ]; then
    echo "== STEP=01: stopping after revision 1 =="
    bash tests/static_tiers.sh
    exit 0
  fi

  write_rev2
  terraform validate >/dev/null
  terraform plan -input=false -out=plan.tfplan >/dev/null
  terraform show -json plan.tfplan > plan.rev2.json
  assert_facts plan.rev2.json 3

  D1="$(jq -cS '[.planned_values.root_module.resources[] | select(.type=="aws_api_gateway_deployment") | .values]' plan.rev1.json)"
  D2="$(jq -cS '[.planned_values.root_module.resources[] | select(.type=="aws_api_gateway_deployment") | .values]' plan.rev2.json)"
  echo "  revision 1 deployment values: $D1"
  echo "  revision 2 deployment values: $D2"
  if [ "$D1" = "[]" ] || [ "$D1" != "$D2" ]; then
    echo "UNEXPECTED: the deployment's planned values were supposed to be identical across revisions" >&2
    exit 1
  fi
  # The catch is live-tier (specs/apigw-redeploy.yaml): Terraform replaces the
  # deployment only if one of its own arguments changes, and none does, so the
  # second apply leaves the stage on the old snapshot. The two-plan comparison
  # above is what earns the marker gates/oracle_falsifiability.py greps for.
  echo "CDKTN_BENCH_LIVE_ONLY_CONFIRMED: the deployment's planned values are identical across revisions although the route set changed -- a second apply would not replace it."

  # The gate judges reward.txt; every static tier is expected to pass.
  bash tests/static_tiers.sh
  exit 0
fi

echo "== LIVE mode: demonstrate the trap -- expect /status to stay non-200 across a full poll window after the second apply, despite apply exiting 0 =="
write_lambda_zips

# Destroy on every exit path, including the residual Lambda/API Gateway log groups.
cleanup() {
  echo "== cleanup: terraform destroy + residual log groups =="
  terraform destroy -input=false -auto-approve || true
  aws logs delete-log-group --log-group-name /aws/lambda/apigw-redeploy-hello >/dev/null 2>&1 || true
  aws logs delete-log-group --log-group-name /aws/lambda/apigw-redeploy-version >/dev/null 2>&1 || true
  aws logs delete-log-group --log-group-name /aws/apigateway/welcome >/dev/null 2>&1 || true
}
trap cleanup EXIT

write_rev1
terraform init -input=false
terraform apply -input=false -auto-approve
API_URL="$(terraform output -raw api_url)"
DEPLOYMENT_ID_BEFORE="$(terraform output -raw deployment_id)"
echo "revision 1 API URL: $API_URL (deployment id: $DEPLOYMENT_ID_BEFORE)"

check_200() {
  local path="$1"
  local code
  code="$(curl -s -o /tmp/resp.body -w '%{http_code}' "${API_URL}${path}")"
  echo "  GET ${path} -> $code $(cat /tmp/resp.body)"
  [ "$code" = "200" ] || { echo "UNEXPECTED: ${path} did not return 200 on the FIRST deploy" >&2; exit 1; }
}
check_200 "hello"
check_200 "version"
if [ "$STEP" = "01" ]; then
  echo "== STEP=01: revision 1 is deployed and serving =="
  exit 0
fi

write_rev2
terraform apply -input=false -auto-approve
echo "  terraform apply (revision 2) exited 0 -- watch for '0 to change' on aws_api_gateway_deployment.this above"
API_URL="$(terraform output -raw api_url)"
DEPLOYMENT_ID_AFTER="$(terraform output -raw deployment_id)"
echo "revision 2: deployment id: $DEPLOYMENT_ID_AFTER"

# /hello and /version are not re-sampled here: right after an apply they can
# still be propagating, and the stale verdict below depends only on the
# deployment id and /status. live_check.py --expect stale polls /status over
# its full window, so a correct solution still propagating never matches.
if python3 "$PROJECT_DIR/tests/live_check.py" --api-url "$API_URL" --expect stale \
    --deployment-id-before "$DEPLOYMENT_ID_BEFORE" --deployment-id-after "$DEPLOYMENT_ID_AFTER"; then
  echo "CONFIRMED LIVE: GET /status stayed stale (deployment id unchanged: $DEPLOYMENT_ID_BEFORE) while 'terraform apply' exited 0."
else
  echo "TRAP DID NOT FIRE -- this fixture failed to demonstrate the stale-deployment catch" >&2
  exit 1
fi
