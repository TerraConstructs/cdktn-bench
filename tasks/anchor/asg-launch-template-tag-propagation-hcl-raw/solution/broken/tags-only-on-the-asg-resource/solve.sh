#!/usr/bin/env bash
# Deliberately-BAD reference solution -- HAND-AUTHORED (SCHEMA.md §8.2
# point 8). Violates the tags-only-on-the-asg-resource catch in the form an
# agent reaches once `terraform init` refuses a flat `tags` map on
# aws_autoscaling_group: the map becomes `tag` blocks with
# propagate_at_launch, the way the provider documents it, and the launch
# template carries no tag_specifications because the group's tags were taken
# to cover the fleet. Instances are tagged; every EBS volume launches untagged
# (Auto Scaling tag propagation never reaches volumes). Plans green; reward 0.0
# at tier 0 through volume-tag-costcenter-present /
# volume-tag-environment-present, which resolve to zero nodes.
#
# On this arm the artifact is the one instance-tags-but-no-volume-tags
# produces: tagging only the group is the commonest way to tag instances and
# not volumes.
set -euo pipefail

cat > main.tf <<'HCL'
resource "aws_vpc" "worker" {
  cidr_block = "10.0.0.0/16"
}

resource "aws_subnet" "worker_a" {
  vpc_id            = aws_vpc.worker.id
  cidr_block        = "10.0.0.0/24"
  availability_zone = "us-east-1a"
}

resource "aws_subnet" "worker_b" {
  vpc_id            = aws_vpc.worker.id
  cidr_block        = "10.0.1.0/24"
  availability_zone = "us-east-1b"
}

resource "aws_launch_template" "worker" {
  name          = "cdktn-bench-worker-fleet"
  image_id      = "ami-0c55b159cbfafe1f0"
  instance_type = "t3.small"
}

resource "aws_autoscaling_group" "worker" {
  min_size            = 2
  max_size            = 6
  vpc_zone_identifier = [aws_subnet.worker_a.id, aws_subnet.worker_b.id]

  launch_template {
    id      = aws_launch_template.worker.id
    version = "$Latest"
  }

  # THE MISTAKE: the tags go on the group, as they would on any other
  # resource. The launch template is never tagged.
  tag {
    key                 = "CostCenter"
    value               = "platform-42"
    propagate_at_launch = true
  }

  tag {
    key                 = "Environment"
    value               = "prod"
    propagate_at_launch = true
  }
}
HCL

bash tests/static_tiers.sh
