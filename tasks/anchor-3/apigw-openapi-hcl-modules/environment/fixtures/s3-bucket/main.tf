# Preflight fixture 1 of 4: a module the configuration names directly.
#
# What it proves: the tf-registry service answers `versions` and `download`,
# the tarball it serves unpacks into `.terraform/modules`, and the module then
# `validate`s against the provider schema out of the filesystem mirror — all
# with no route to anything but loopback (`docker run --network none`).
terraform {
  required_version = ">= 1.15"
  required_providers {
    aws = {
      source  = "hashicorp/aws"
      version = "6.74.0"
    }
  }
}

# Dummy, non-functional credentials plus `skip_*` flags — never used to sign a
# real API call. `validate` needs none of this; it keeps the fixture
# plannable without network access.
provider "aws" {
  region = "us-east-1"

  access_key = "AKIAIOSFODNN7EXAMPLE"
  secret_key = "dummy-secret-key-not-real"

  skip_credentials_validation = true
  skip_requesting_account_id  = true
  skip_region_validation      = true
  skip_metadata_api_check     = true

  default_tags {
    tags = {
      project = "preflight"
    }
  }
}

module "preflight_bucket" {
  source  = "terraform-aws-modules/s3-bucket/aws"
  version = "5.18.0"

  bucket = "preflight-example"
}
