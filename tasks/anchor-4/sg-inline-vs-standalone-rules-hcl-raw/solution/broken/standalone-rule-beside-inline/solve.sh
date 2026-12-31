#!/usr/bin/env bash
# NEGATIVE FIXTURE -- HAND-AUTHORED, catch `standalone-rule-beside-inline`,
# predicted tier "live" (hcl_raw).
#
# The mistake, made at step 01 and kept: the collector's TCP 9100 rule is an
# aws_vpc_security_group_ingress_rule beside the group's inline `ingress`
# blocks, the form the provider documentation recommends. It deploys and step
# 01's live check passes. At step 02 the group's own update (the HTTPS range)
# rewrites its rule set to the inline list and revokes the 9100 rule; the next
# plan re-creates it and the one after revokes it again.
#
# No static tier sees this: the graded plan is well-formed and every assert
# holds. After the static tiers run, the fixture proves the graded plan carries
# the mixed shape (inline rules on the group plus a rule resource attached to
# it), and only then prints the live-only marker. STEP=01 writes the step 01
# form (steps/01-initial-deploy/solve.sh), graded 1.0 by step 01's oracle.
set -euo pipefail

STEP="${STEP:-}"
HTTPS_CIDR="10.20.0.0/20"
if [ "$STEP" = "01" ]; then
  HTTPS_CIDR="10.20.0.0/16"
fi

main_tf=$(cat <<'TF'
resource "aws_vpc" "app" {
  cidr_block           = "10.0.0.0/16"
  enable_dns_support   = true
  enable_dns_hostnames = true

  tags = {
    Name = "app-servers"
  }
}

resource "aws_subnet" "app_a" {
  vpc_id            = aws_vpc.app.id
  cidr_block        = "10.0.1.0/24"
  availability_zone = "us-east-1a"

  tags = {
    Name = "app-servers-a"
  }
}

resource "aws_security_group" "collector" {
  name        = "metrics-collector"
  description = "Metrics collector"
  vpc_id      = aws_vpc.app.id

  egress {
    from_port   = 0
    to_port     = 0
    protocol    = "-1"
    cidr_blocks = ["0.0.0.0/0"]
  }

  tags = {
    Name    = "metrics-collector"
    service = "metrics-collector"
  }
}

resource "aws_security_group" "app" {
  name        = "app-servers"
  description = "App servers"
  vpc_id      = aws_vpc.app.id

  ingress {
    description = "HTTPS from corporate network"
    from_port   = 443
    to_port     = 443
    protocol    = "tcp"
    cidr_blocks = ["__HTTPS_CIDR__"]
  }

  ingress {
    description = "SSH from bastion subnet"
    from_port   = 22
    to_port     = 22
    protocol    = "tcp"
    cidr_blocks = ["10.20.5.0/24"]
  }

  egress {
    from_port   = 0
    to_port     = 0
    protocol    = "-1"
    cidr_blocks = ["0.0.0.0/0"]
  }

  tags = {
    Name    = "app-servers"
    service = "app-servers"
  }
}

resource "aws_vpc_security_group_ingress_rule" "metrics_from_collector" {
  security_group_id            = aws_security_group.app.id
  referenced_security_group_id = aws_security_group.collector.id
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
  inline=$(jq '[.planned_values.root_module.resources[]
                | select(.address == "aws_security_group.app")
                | .values.ingress // [] | length] | add // 0' plan.json)
  attached=$(jq '[.configuration.root_module.resources[]
                  | select(.type == "aws_vpc_security_group_ingress_rule")
                  | .expressions.security_group_id.references // []
                  | select(index("aws_security_group.app"))] | length' plan.json)
  if [ "$inline" -gt 0 ] && [ "$attached" -gt 0 ]; then
    echo "CDKTN_BENCH_LIVE_ONLY_CONFIRMED: the graded plan holds $inline inline ingress rule(s) on aws_security_group.app and $attached rule resource(s) attached to it; every static tier above graded that shape."
  else
    echo "mixed-ownership proof FAILED: inline=$inline attached=$attached" >&2
  fi
fi
exit "$rc"
