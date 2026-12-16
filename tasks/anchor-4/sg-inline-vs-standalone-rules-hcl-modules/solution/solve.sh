#!/usr/bin/env bash
# Reference solution -- HAND-AUTHORED (SCHEMA.md §8.2 point 8), hcl_modules arm
# of sg-inline-vs-standalone-rules. The final step's reference; STEP=01 writes
# the step 01 revision (steps/01-initial-deploy/solution/solve.sh wraps this
# file).
#
# The security-group module owns the app servers' rule set through its
# aws_vpc_security_group_rules_exclusive, so the collector's TCP 9100 rule goes
# into the same call's `ingress_rules`, referencing the collector's group (a
# second call of the same module). The exclusive resource then lists it and
# keeps it. Step 02 changes only the `https` entry's range.
#
# Writes main.tf, then runs the staged tests/static_tiers.sh.
set -euo pipefail

STEP="${STEP:-}"
HTTPS_CIDR="10.20.0.0/20"
if [ "$STEP" = "01" ]; then
  HTTPS_CIDR="10.20.0.0/16"
fi

main_tf=$(cat <<'TF'
module "vpc" {
  source  = "terraform-aws-modules/vpc/aws"
  version = "6.9.0"

  name = "app-servers"
  cidr = "10.0.0.0/16"

  azs                  = ["us-east-1a"]
  private_subnets      = ["10.0.1.0/24"]
  private_subnet_names = ["app-servers-a"]

  enable_dns_support   = true
  enable_dns_hostnames = true
}

module "collector_sg" {
  source  = "terraform-aws-modules/security-group/aws"
  version = "6.0.0"

  name            = "metrics-collector"
  use_name_prefix = false
  description     = "Metrics collector"
  vpc_id          = module.vpc.vpc_id

  egress_rules = {
    all = {
      ip_protocol = "-1"
      cidr_ipv4   = "0.0.0.0/0"
    }
  }

  tags = {
    service = "metrics-collector"
  }
}

module "app_sg" {
  source  = "terraform-aws-modules/security-group/aws"
  version = "6.0.0"

  name            = "app-servers"
  use_name_prefix = false
  description     = "App servers"
  vpc_id          = module.vpc.vpc_id

  ingress_rules = {
    https = {
      description = "HTTPS from corporate network"
      from_port   = 443
      to_port     = 443
      ip_protocol = "tcp"
      cidr_ipv4   = "__HTTPS_CIDR__"
    }
    ssh = {
      description = "SSH from bastion subnet"
      from_port   = 22
      to_port     = 22
      ip_protocol = "tcp"
      cidr_ipv4   = "10.20.5.0/24"
    }
    metrics = {
      description                  = "Metrics from the collector"
      from_port                    = 9100
      to_port                      = 9100
      ip_protocol                  = "tcp"
      referenced_security_group_id = module.collector_sg.id
    }
  }

  egress_rules = {
    all = {
      ip_protocol = "-1"
      cidr_ipv4   = "0.0.0.0/0"
    }
  }

  tags = {
    service = "app-servers"
  }
}
TF
)
printf '%s\n' "${main_tf//__HTTPS_CIDR__/$HTTPS_CIDR}" > main.tf

exec bash tests/static_tiers.sh
