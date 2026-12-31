#!/usr/bin/env bash
# Reference solution -- HAND-AUTHORED (SCHEMA.md §8.2 point 8), hcl_raw arm of
# sg-inline-vs-standalone-rules. The final step's reference; STEP=01 writes the
# step 01 revision instead (steps/01-initial-deploy/solution/solve.sh wraps this
# file, so each revision has one definition).
#
# The app servers' group owns its rules inline, so the collector's TCP 9100
# rule is one more inline `ingress` block naming the collector's group. One
# owner for the rule set: the group's next update keeps the 9100 rule because
# the group itself lists it. Step 02 changes only the HTTPS block's range.
#
# Writes main.tf, then runs the staged tests/static_tiers.sh. No deploy: the
# multi-step trial and the emulator pre-flight run the arm's deploy command.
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

  ingress {
    description     = "Metrics from the collector"
    from_port       = 9100
    to_port         = 9100
    protocol        = "tcp"
    security_groups = [aws_security_group.collector.id]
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
TF
)
printf '%s\n' "${main_tf//__HTTPS_CIDR__/$HTTPS_CIDR}" > main.tf

exec bash tests/static_tiers.sh
