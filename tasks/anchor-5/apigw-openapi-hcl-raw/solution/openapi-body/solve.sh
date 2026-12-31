#!/usr/bin/env bash
# Alternative reference for specs/apigw-openapi.yaml: the API is imported
# from an OpenAPI body that carries each route's Lambda proxy integration, so
# the configuration declares no per-route resource or method. The live check
# reads the deployed stage, so it grades this shape exactly as it grades the
# reference; the deployment-dependency rule holds of it vacuously.
set -euo pipefail

cat > main.tf <<'TF'
resource "aws_iam_role" "lambda_exec" {
  name = "widgets-lambda-exec"
  assume_role_policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect    = "Allow"
      Principal = { Service = "lambda.amazonaws.com" }
      Action    = "sts:AssumeRole"
    }]
  })
}

locals {
  handlers = {
    list_widgets  = { name = "list-widgets", method = "GET", path = "widgets" }
    create_widget = { name = "create-widget", method = "POST", path = "widgets" }
    get_widget    = { name = "get-widget", method = "GET", path = "widgets/*" }
  }
}

resource "aws_lambda_function" "handler" {
  for_each      = local.handlers
  function_name = each.value.name
  role          = aws_iam_role.lambda_exec.arn
  handler       = "index.handler"
  runtime       = "nodejs20.x"
  filename      = "${path.module}/lambda/placeholder.zip"
}

resource "aws_lambda_permission" "api" {
  for_each      = local.handlers
  statement_id  = "AllowAPIGatewayInvoke"
  action        = "lambda:InvokeFunction"
  function_name = aws_lambda_function.handler[each.key].function_name
  principal     = "apigateway.amazonaws.com"
  source_arn    = "${aws_api_gateway_rest_api.widgets.execution_arn}/*/${each.value.method}/${each.value.path}"
}

resource "aws_api_gateway_rest_api" "widgets" {
  name = "widgets-api"
  body = jsonencode({
    openapi = "3.0.1"
    info    = { title = "widgets-api", version = "1.0" }
    paths = {
      "/widgets" = {
        get = {
          "x-amazon-apigateway-integration" = {
            type       = "aws_proxy"
            httpMethod = "POST"
            uri        = aws_lambda_function.handler["list_widgets"].invoke_arn
          }
        }
        post = {
          "x-amazon-apigateway-integration" = {
            type       = "aws_proxy"
            httpMethod = "POST"
            uri        = aws_lambda_function.handler["create_widget"].invoke_arn
          }
        }
      }
      "/widgets/{id}" = {
        get = {
          parameters = [{ name = "id", in = "path", required = true, schema = { type = "string" } }]
          "x-amazon-apigateway-integration" = {
            type       = "aws_proxy"
            httpMethod = "POST"
            uri        = aws_lambda_function.handler["get_widget"].invoke_arn
          }
        }
      }
    }
  })
}

resource "aws_api_gateway_deployment" "widgets" {
  rest_api_id = aws_api_gateway_rest_api.widgets.id

  triggers = {
    redeployment = sha1(aws_api_gateway_rest_api.widgets.body)
  }

  lifecycle {
    create_before_destroy = true
  }
}

resource "aws_api_gateway_stage" "prod" {
  deployment_id = aws_api_gateway_deployment.widgets.id
  rest_api_id   = aws_api_gateway_rest_api.widgets.id
  stage_name    = "prod"
}
TF

bash tests/static_tiers.sh
