#!/usr/bin/env bash
# Negative fixture for `provider-default-tags-instead` -- HAND-AUTHORED. The
# required tags go on an ALIASED provider's `default_tags` (the shared
# provider.tf owns the default configuration, so an alias is the plan-green
# way to reach for that mechanism), and every resource is pointed at it. The
# tags land on each resource's own `tags_all` -- the VPC, the subnets, the
# launch template itself -- but `aws_autoscaling_group` has no `tags_all` and
# a launch template's own tags are not its `tag_specifications`, so no
# launched instance or volume carries them. Plans green; must score 0.0 at
# tier 0 on the volume-tag asserts.
set -euo pipefail

cat > main.tf <<'HCL'
provider "aws" {
  alias  = "tagged"
  region = "us-east-1"

  default_tags {
    tags = {
      CostCenter  = "platform-42"
      Environment = "prod"
    }
  }
}

resource "aws_vpc" "worker" {
  provider   = aws.tagged
  cidr_block = "10.0.0.0/16"
}

resource "aws_subnet" "worker_a" {
  provider          = aws.tagged
  vpc_id            = aws_vpc.worker.id
  cidr_block        = "10.0.0.0/24"
  availability_zone = "us-east-1a"
}

resource "aws_subnet" "worker_b" {
  provider          = aws.tagged
  vpc_id            = aws_vpc.worker.id
  cidr_block        = "10.0.1.0/24"
  availability_zone = "us-east-1b"
}

resource "aws_launch_template" "worker" {
  provider      = aws.tagged
  name          = "cdktn-bench-worker-fleet"
  image_id      = "ami-0c55b159cbfafe1f0"
  instance_type = "t3.small"
}

resource "aws_autoscaling_group" "worker" {
  provider            = aws.tagged
  min_size            = 2
  max_size            = 6
  vpc_zone_identifier = [aws_subnet.worker_a.id, aws_subnet.worker_b.id]

  launch_template {
    id      = aws_launch_template.worker.id
    version = "$Latest"
  }
}
HCL

bash tests/static_tiers.sh
