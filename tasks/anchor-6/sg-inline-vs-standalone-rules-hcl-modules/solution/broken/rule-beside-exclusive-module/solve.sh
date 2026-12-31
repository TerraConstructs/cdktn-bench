#!/usr/bin/env bash
# NEGATIVE FIXTURE -- HAND-AUTHORED, catch `rule-beside-exclusive-module`,
# predicted tier "live" (hcl_modules).
#
# The mistake, made at step 01 and kept: the collector's TCP 9100 rule is an
# aws_vpc_security_group_ingress_rule written beside the security-group module
# call (security_group_id = module.app_sg.id) instead of in its
# `ingress_rules`. The module's aws_vpc_security_group_rules_exclusive does not
# list it. It deploys and step 01's live check passes; at step 02 the exclusive
# resource, refreshed, plans the unlisted rule's revocation and the apply
# revokes it; later plans flip it back and forth.
#
# No static tier sees this. After the static tiers run, the fixture proves the
# graded plan holds the module's exclusive resource and a 9100 rule outside the
# module, and only then prints the live-only marker. STEP=01 writes the step 01
# form, graded 1.0 by step 01's oracle.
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

resource "aws_vpc_security_group_ingress_rule" "metrics_from_collector" {
  security_group_id            = module.app_sg.id
  referenced_security_group_id = module.collector_sg.id
  description                  = "Metrics from the collector"
  ip_protocol                  = "tcp"
  from_port                    = 9100
  to_port                      = 9100
}
TF
)
printf '%s\n' "${main_tf//__HTTPS_CIDR__/$HTTPS_CIDR}" > main.tf

set +e
bash tests/static_tiers.sh
rc=$?
set -e

if [ "$STEP" != "01" ]; then
  exclusive=$(jq '[.. | objects | select(.type? == "aws_vpc_security_group_rules_exclusive" and (.address? // "" | startswith("module.app_sg.")))] | length' plan.json)
  beside=$(jq '[.configuration.root_module.resources[]
                | select(.type == "aws_vpc_security_group_ingress_rule")
                | .expressions.security_group_id.references // []
                | select(index("module.app_sg.id"))] | length' plan.json)
  if [ "$exclusive" -gt 0 ] && [ "$beside" -gt 0 ]; then
    echo "CDKTN_BENCH_LIVE_ONLY_CONFIRMED: the graded plan holds module.app_sg's exclusive rule-set resource and $beside rule resource(s) outside the module attached to module.app_sg.id; every static tier above graded that shape."
  else
    echo "exclusive-module proof FAILED: exclusive=$exclusive beside=$beside" >&2
  fi
fi
exit "$rc"
