#!/usr/bin/env bash
# NEGATIVE FIXTURE -- HAND-AUTHORED, catch `https-still-open-to-old-range`,
# predicted tier "1". Step 02 adds a second HTTPS entry for 10.20.0.0/20 and
# keeps the 10.20.0.0/16 one, so HTTPS is not admitted from the new range only.
# Step 01 is the reference's.
set -euo pipefail

cat > main.tf <<'TF'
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
      cidr_ipv4   = "10.20.0.0/16"
    }
    https_new = {
      description = "HTTPS from the corporate /20"
      from_port   = 443
      to_port     = 443
      ip_protocol = "tcp"
      cidr_ipv4   = "10.20.0.0/20"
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

exec bash tests/static_tiers.sh
