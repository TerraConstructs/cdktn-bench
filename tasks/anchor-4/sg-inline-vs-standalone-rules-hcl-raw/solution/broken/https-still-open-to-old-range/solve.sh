#!/usr/bin/env bash
# NEGATIVE FIXTURE -- HAND-AUTHORED, catch `https-still-open-to-old-range`,
# predicted tier "1". Step 02 adds HTTPS from 10.20.0.0/20 as a second inline
# block and leaves the 10.20.0.0/16 block, so HTTPS is not admitted from the
# new range only. Step 01 is the reference's.
set -euo pipefail

cat > main.tf <<'TF'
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
    cidr_blocks = ["10.20.0.0/16"]
  }

  ingress {
    description = "HTTPS from the corporate /20"
    from_port   = 443
    to_port     = 443
    protocol    = "tcp"
    cidr_blocks = ["10.20.0.0/20"]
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

exec bash tests/static_tiers.sh
