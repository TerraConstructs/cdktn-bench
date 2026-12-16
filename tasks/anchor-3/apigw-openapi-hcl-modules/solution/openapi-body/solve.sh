#!/usr/bin/env bash
# Alternative reference for specs/apigw-openapi.yaml: the API is imported
# from an OpenAPI body that carries each route's Lambda proxy integration, so
# the configuration declares no per-route resource or method. The live check
# reads the deployed stage, so it grades this shape exactly as it grades the
# reference; the deployment-dependency rule holds of it vacuously.
# The Lambda side is the reference's: one `terraform-aws-modules/lambda/aws`
# call per route, its invoke permission from `allowed_triggers`.
set -euo pipefail

cat > main.tf <<'TF'
module "list_widgets" {
  source  = "terraform-aws-modules/lambda/aws"
  version = "8.13.4"

  function_name = "list-widgets"
  handler       = "index.handler"
  runtime       = "nodejs20.x"

  create_package         = false
  local_existing_package = "${path.module}/lambda/placeholder.zip"

  # The module would otherwise also permission the function's published
  # version; nothing here publishes one.
  create_current_version_allowed_triggers = false

  allowed_triggers = {
    api = {
      service    = "apigateway"
      source_arn = "${aws_api_gateway_rest_api.widgets.execution_arn}/*/GET/widgets"
    }
  }
}

module "create_widget" {
  source  = "terraform-aws-modules/lambda/aws"
  version = "8.13.4"

  function_name = "create-widget"
  handler       = "index.handler"
  runtime       = "nodejs20.x"

  create_package         = false
  local_existing_package = "${path.module}/lambda/placeholder.zip"

  create_current_version_allowed_triggers = false

  allowed_triggers = {
    api = {
      service    = "apigateway"
      source_arn = "${aws_api_gateway_rest_api.widgets.execution_arn}/*/POST/widgets"
    }
  }
}

module "get_widget" {
  source  = "terraform-aws-modules/lambda/aws"
  version = "8.13.4"

  function_name = "get-widget"
  handler       = "index.handler"
  runtime       = "nodejs20.x"

  create_package         = false
  local_existing_package = "${path.module}/lambda/placeholder.zip"

  create_current_version_allowed_triggers = false

  allowed_triggers = {
    api = {
      service    = "apigateway"
      source_arn = "${aws_api_gateway_rest_api.widgets.execution_arn}/*/GET/widgets/*"
    }
  }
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
            uri        = module.list_widgets.lambda_function_invoke_arn
          }
        }
        post = {
          "x-amazon-apigateway-integration" = {
            type       = "aws_proxy"
            httpMethod = "POST"
            uri        = module.create_widget.lambda_function_invoke_arn
          }
        }
      }
      "/widgets/{id}" = {
        get = {
          parameters = [{ name = "id", in = "path", required = true, schema = { type = "string" } }]
          "x-amazon-apigateway-integration" = {
            type       = "aws_proxy"
            httpMethod = "POST"
            uri        = module.get_widget.lambda_function_invoke_arn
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
