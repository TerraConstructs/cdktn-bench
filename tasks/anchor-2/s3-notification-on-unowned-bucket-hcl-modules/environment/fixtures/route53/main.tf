# Preflight fixture 2 of 4: a module whose OWN source resolves a second module.
#
# route53 6.5.1's main.tf:114 calls `terraform-aws-modules/kms/aws` at 4.0.0
# with no `count`/`for_each` on the call, so `init` must fetch kms 4.0.0 from
# the registry even though `enable_dnssec` defaults false and the key is never
# created. That second hop is why the registry carries kms twice (4.2.2, the
# newest, and this pinned 4.0.0): a registry that served only the newest
# version of each name would pass fixture 1 and fail here.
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

module "preflight_zone" {
  source  = "terraform-aws-modules/route53/aws"
  version = "6.5.1"

  name = "preflight.example.com"
}
