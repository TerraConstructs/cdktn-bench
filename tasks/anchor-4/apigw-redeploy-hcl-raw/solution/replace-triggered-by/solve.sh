#!/usr/bin/env bash
# Alternative reference for specs/apigw-redeploy.yaml on hcl_raw: the
# deployment carries no `triggers`; `lifecycle.replace_triggered_by` names a
# `terraform_data` whose input hashes every route's plan-time-static fields, so
# adding a route updates that input and Terraform replaces the deployment.
# Naming the integrations themselves would not work: a newly created
# referenced resource does not trigger a replacement. Everything else is
# solution/solve.sh. The offline mode plans both revisions and requires the
# hash input to change; LIVE=1 deploys both and polls the stage.
#
# steps/01-initial-deploy/solve.sh is this shape's step-01 form, so the
# step-replaying gates reach step 02 from this shape rather than from the
# reference's `triggers`.
set -euo pipefail

LIVE="${LIVE:-0}"
PROJECT_DIR="$(pwd)"

# STEP=01 stops after revision 1 and runs the staged step-01 tiers.
STEP="${STEP:-}"
mkdir -p lambda lambda-src

write_lambda_zips() {
  # hcl_raw has no Code.fromInline() equivalent -- aws_lambda_function
  # always needs a real archive. Built here (not seeded) so this solve.sh
  # is self-contained for BOTH offline plan (any bytes suffice for
  # filebase64sha256) and LIVE apply (needs a REAL, working zip).
  cat > lambda-src/hello.js <<'JS'
exports.handler = async () => ({ statusCode: 200, body: "hello" });
JS
  cat > lambda-src/version.js <<'JS'
exports.handler = async () => ({ statusCode: 200, body: JSON.stringify({ version: "1.0.0" }) });
JS
  ( cd lambda-src && cp hello.js index.js && python3 -m zipfile -c ../lambda/hello.zip index.js && rm index.js )
  ( cd lambda-src && cp version.js index.js && python3 -m zipfile -c ../lambda/version.zip index.js && rm index.js )
}

# This script writes no provider.tf of its own. The SEEDED ./provider.tf
# (arms/hcl-raw/environment/workspace/provider.tf, already present in this
# workspace) carries a bare `provider "aws"` block that resolves ambient
# AWS credentials, and it is not agent-owned -- leaving it untouched is
# exactly what this scenario's instruction.md tells a real agent to do.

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

resource "terraform_data" "api_shape" {
  input = sha1(jsonencode([
      aws_api_gateway_resource.hello.path_part,
      aws_api_gateway_method.hello_get.http_method,
      aws_api_gateway_method.hello_get.authorization,
      aws_api_gateway_integration.hello_get.type,
      aws_api_gateway_integration.hello_get.integration_http_method,
      aws_api_gateway_resource.version.path_part,
      aws_api_gateway_method.version_get.http_method,
      aws_api_gateway_method.version_get.authorization,
      aws_api_gateway_integration.version_get.type,
      aws_api_gateway_integration.version_get.integration_http_method,
    ]))
}

resource "aws_api_gateway_deployment" "this" {
  rest_api_id = aws_api_gateway_rest_api.api.id

  lifecycle {
    create_before_destroy = true
    replace_triggered_by  = [terraform_data.api_shape]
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

resource "terraform_data" "api_shape" {
  input = sha1(jsonencode([
      aws_api_gateway_resource.hello.path_part,
      aws_api_gateway_method.hello_get.http_method,
      aws_api_gateway_method.hello_get.authorization,
      aws_api_gateway_integration.hello_get.type,
      aws_api_gateway_integration.hello_get.integration_http_method,
      aws_api_gateway_resource.version.path_part,
      aws_api_gateway_method.version_get.http_method,
      aws_api_gateway_method.version_get.authorization,
      aws_api_gateway_integration.version_get.type,
      aws_api_gateway_integration.version_get.integration_http_method,
      aws_api_gateway_resource.status.path_part,
      aws_api_gateway_method.status_get.http_method,
      aws_api_gateway_method.status_get.authorization,
      aws_api_gateway_integration.status_get.type,
      aws_api_gateway_integration.status_get.request_templates,
      aws_api_gateway_integration_response.status_get_200.response_templates,
    ]))
}

resource "aws_api_gateway_deployment" "this" {
  rest_api_id = aws_api_gateway_rest_api.api.id

  lifecycle {
    create_before_destroy = true
    replace_triggered_by  = [terraform_data.api_shape]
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
TF
}

assert_facts() {
  local plan="$1" expected_methods="$2"
  local methods
  methods="$(jq '[.planned_values.root_module.resources[] | select(.type=="aws_api_gateway_method")] | length' "$plan")"
  [ "$methods" = "$expected_methods" ] || { echo "FALSIFIED: expected $expected_methods methods, got $methods in $plan" >&2; exit 1; }
  jq -e '.planned_values.root_module.resources[] | select(.type=="aws_api_gateway_rest_api")' "$plan" >/dev/null || { echo "FALSIFIED: no rest_api in $plan" >&2; exit 1; }
  jq -e '.planned_values.root_module.resources[] | select(.type=="aws_api_gateway_deployment")' "$plan" >/dev/null || { echo "FALSIFIED: no deployment in $plan" >&2; exit 1; }
  echo "  OK: $expected_methods methods, rest_api + deployment present in $plan"
}

assert_hash_changed() {
  local plan1="$1" plan2="$2"
  local h1 h2
  h1="$(jq -r '.planned_values.root_module.resources[] | select(.address=="terraform_data.api_shape") | .values.input' "$plan1")"
  h2="$(jq -r '.planned_values.root_module.resources[] | select(.address=="terraform_data.api_shape") | .values.input' "$plan2")"
  echo "  revision 1 terraform_data.api_shape input: $h1"
  echo "  revision 2 terraform_data.api_shape input: $h2"
  [ -n "$h1" ] && [ "$h1" != "null" ] || { echo "FALSIFIED: revision 1 has no resolved api_shape hash" >&2; exit 1; }
  [ "$h1" != "$h2" ] || { echo "FALSIFIED: api_shape did NOT change between revisions -- no new deployment would be created" >&2; exit 1; }
  echo "  OK: hash changed -- terraform will replace the deployment on redeploy"
}

if [ "$LIVE" != "1" ]; then
  echo "== OFFLINE static-proof mode (LIVE unset/0): plan twice (no apply, no state), diff the api_shape hash =="
  write_lambda_zips

  write_rev1
  terraform init -input=false >/dev/null
  terraform validate >/dev/null
  terraform plan -input=false -out=plan.tfplan >/dev/null
  terraform show -json plan.tfplan > plan.rev1.json
  assert_facts plan.rev1.json 2

  if [ "$STEP" = "01" ]; then
    echo "== STEP=01: stopping after revision 1 (steps/01-initial-deploy reference solution) =="
    if [ -f tests/static_tiers.sh ]; then
      echo "== tests/static_tiers.sh found -- running it against revision 1 =="
      bash tests/static_tiers.sh
    else
      echo "== NOTE: tests/static_tiers.sh not present -- the offline proof above is the full check =="
    fi
    exit 0
  fi

  write_rev2
  terraform validate >/dev/null
  terraform plan -input=false -out=plan.tfplan >/dev/null
  terraform show -json plan.tfplan > plan.rev2.json
  assert_facts plan.rev2.json 3
  jq -e '.planned_values.root_module.resources[] | select(.type=="aws_api_gateway_integration") | select(.values.type=="MOCK")' plan.rev2.json >/dev/null \
    || { echo "FALSIFIED: no MOCK integration in revision 2" >&2; exit 1; }

  assert_hash_changed plan.rev1.json plan.rev2.json

  if [ -f tests/static_tiers.sh ]; then
    echo "== tests/static_tiers.sh found -- running it too =="
    bash tests/static_tiers.sh
  else
    echo "== NOTE: tests/static_tiers.sh not present yet (generator/spec work pending) -- offline proof above is the full check for now =="
  fi
  exit 0
fi

echo "== LIVE mode: real deploy -> curl -> modify -> re-deploy -> curl =="
echo "Account/region guardrail: this must be running with creds scoped to 886312446417 / us-east-1 only."

# Cleanup runs on ANY exit path (pass, live_check failure, or a mid-script
# error) -- CONTEXT's own rule: always delete live resources created,
# leave the account as found. Finding 7 fix (2026-08-06): `terraform
# destroy` alone does NOT remove the CloudWatch Logs log groups Lambda/API
# Gateway auto-create on first invocation (/aws/lambda/apigw-redeploy-hello,
# /aws/lambda/apigw-redeploy-version, /aws/apigateway/welcome) -- confirmed
# residual after every prior LIVE proof run in this review. Deleted
# explicitly here; `|| true` throughout since a log group may not exist
# yet (e.g. a failure before either function was ever invoked).
cleanup() {
  echo "== cleanup: terraform destroy + residual log groups (finding 7) =="
  terraform destroy -input=false -auto-approve || true
  aws logs delete-log-group --log-group-name /aws/lambda/apigw-redeploy-hello >/dev/null 2>&1 || true
  aws logs delete-log-group --log-group-name /aws/lambda/apigw-redeploy-version >/dev/null 2>&1 || true
  aws logs delete-log-group --log-group-name /aws/apigateway/welcome >/dev/null 2>&1 || true
}
trap cleanup EXIT

write_lambda_zips

write_rev1
terraform init -input=false
terraform apply -input=false -auto-approve
API_URL="$(terraform output -raw api_url)"
echo "revision 1 API URL: $API_URL"

# Finding 1 fix: bounded POLL (tests/live_check.py), not a single
# immediate curl -- API Gateway stage-propagation latency after a fresh
# deploy needs real margin (measured up to 60s on other arms; hcl-raw
# itself measured 30s). check_200 below stays a quick, cheap regression
# check for /hello and /version right after the FIRST deploy only
# (proxy integrations, unaffected by the MOCK-route propagation lag a
# control test isolated -- so an immediate sample here is sound). Finding
# 6 fix (2026-08-07): the identical pair used to also run immediately
# after the SECOND deploy, on the same un-polled single curl -- exactly
# the riskiest sample point (see docs/apigw-redeploy-mechanics.md's own
# propagation-window note) -- dropped; live_check.py's check_ok() below
# already polls /hello and /version (REGRESSION_POLL_TIMEOUT_S) as part
# of its own --expect ok contract, so that regression coverage still
# exists, just bounded instead of a single sample.
check_200() {
  local path="$1"
  local code
  code="$(curl -s -o /tmp/resp.body -w '%{http_code}' "${API_URL}${path}")"
  echo "  GET ${path} -> $code $(cat /tmp/resp.body)"
  [ "$code" = "200" ] || { echo "LIVE CHECK FAILED: ${path} did not return 200" >&2; exit 1; }
}

check_200 "hello"
check_200 "version"

if [ "$STEP" = "01" ]; then
  echo "== STEP=01: revision 1 is deployed and serving; stopping before the change request =="
  # Step 01's own live_check.py (2-route contract) -- staged at tests/ by
  # whoever invoked this. The EXIT trap still tears the account down, which
  # is correct for this MANUAL proof shape: it proves "revision 1 deploys and
  # serves", it is not the trial (in a real trial the AGENT deploys and
  # nothing is destroyed until the post-trial reset).
  python3 "$PROJECT_DIR/tests/live_check.py" --api-url "$API_URL" --expect ok
  exit 0
fi

write_rev2
terraform apply -input=false -auto-approve
API_URL="$(terraform output -raw api_url)"
echo "revision 2 API URL (should be identical -- same stage): $API_URL"

# Finding 5 fix: the SAME shared checker (tests/live_check.py) the
# broken/*/solve.sh fixtures below call with --expect stale, called here
# with --expect ok -- one implementation, not two ad hoc ones. Finding 1's
# fix lives inside it (POLL_TIMEOUT_S=180, bounded retry, never a single
# immediate curl). Finding 3's fix is also there: only behavioral facts
# are asserted (exact /status body + /hello + /version regression-free),
# no deployment-count/stage-pointer assertion. Finding 6 fix: this is now
# the ONLY /hello and /version check after the second deploy (see
# check_200's own comment above for why the bare immediate pair was
# dropped here).
python3 "$PROJECT_DIR/tests/live_check.py" --api-url "$API_URL" --expect ok
