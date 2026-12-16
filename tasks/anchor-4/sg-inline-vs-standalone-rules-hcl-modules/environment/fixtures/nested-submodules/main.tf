# Preflight fixture 3 of 4: a registry module that calls its OWN submodules by
# relative path.
#
# ecs 7.8.0's root main.tf calls `./modules/cluster` and `./modules/service`,
# and the latter calls `../container-definition`, so `.terraform/modules/
# modules.json` records three entries whose `Source` is a relative path and not
# a registry address. The registry-source rule applies to the calls the ROOT
# module makes (a `Key` with no dot); everything below one of those belongs to
# the installed module's own tree.
#
# preflight.sh asserts both halves here: the root call is a registry source,
# and at least three nested entries are not, so the scoped rule is exercised
# rather than passing vacuously the way it does on the other fixtures.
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

module "preflight_cluster" {
  source  = "terraform-aws-modules/ecs/aws"
  version = "7.8.0"

  cluster_name = "preflight"
}
