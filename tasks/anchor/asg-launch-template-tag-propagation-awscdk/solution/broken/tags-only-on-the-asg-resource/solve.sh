#!/usr/bin/env bash
# Deliberately-BAD reference solution -- HAND-AUTHORED (SCHEMA.md §8.2
# point 8). Violates the tags-only-on-the-asg-resource catch in the form an
# agent reaches once tsc refuses a `tags:` prop on the group: it tags the
# Auto Scaling group with `Tags.of(fleet)` and nothing else. The launch
# template is a sibling construct, so the aspect never reaches it and its
# TagSpecifications stays empty. Instances are tagged through PropagateAtLaunch;
# every EBS volume launches untagged. Builds and synthesizes green; reward 0.0
# at tier 0 through volume-tag-costcenter-present /
# volume-tag-environment-present, which resolve to zero nodes.
#
# On this arm the artifact is the one instance-tags-but-no-volume-tags
# produces: an L2 LaunchTemplate renders its tags into both the instance and
# the volume TagSpecifications, so the group's own tags are the only way to
# tag instances and not volumes.
set -euo pipefail

cat > lib/scenario-stack.ts <<'TS'
import * as cdk from "aws-cdk-lib";
import * as ec2 from "aws-cdk-lib/aws-ec2";
import * as autoscaling from "aws-cdk-lib/aws-autoscaling";
import { Construct } from "constructs";

export class ScenarioStack extends cdk.Stack {
  constructor(scope: Construct, id: string, props?: cdk.StackProps) {
    super(scope, id, props);

    const vpc = new ec2.Vpc(this, "WorkerVpc", {
      maxAzs: 2,
      natGateways: 0,
      subnetConfiguration: [
        {
          name: "Private",
          subnetType: ec2.SubnetType.PRIVATE_ISOLATED,
          cidrMask: 24,
        },
      ],
    });

    const launchTemplate = new ec2.LaunchTemplate(this, "WorkerLaunchTemplate", {
      instanceType: new ec2.InstanceType("t3.small"),
      machineImage: ec2.MachineImage.genericLinux({
        "us-east-1": "ami-0c55b159cbfafe1f0",
      }),
    });

    const fleet = new autoscaling.AutoScalingGroup(this, "WorkerFleet", {
      vpc,
      vpcSubnets: { subnetType: ec2.SubnetType.PRIVATE_ISOLATED },
      launchTemplate,
      minCapacity: 2,
      maxCapacity: 6,
    });

    // THE MISTAKE: the tags go on the group, as they would on any other
    // resource. The sibling launch template is never tagged.
    cdk.Tags.of(fleet).add("CostCenter", "platform-42");
    cdk.Tags.of(fleet).add("Environment", "prod");
  }
}
TS

bash tests/static_tiers.sh
