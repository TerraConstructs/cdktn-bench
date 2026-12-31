# Terraform and AWS provider settings for this configuration. Shared
# configuration: do not edit. Resources belong in main.tf.

terraform {
  required_version = ">= 1.15"
  required_providers {
    aws = {
      source  = "hashicorp/aws"
      version = "6.74.0"
    }
  }
}

provider "aws" {
  region = "us-east-1"

  default_tags {
    tags = {
      project = "platform"
    }
  }
}
