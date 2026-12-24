#!/usr/bin/env bash
# Deliberately-BAD reference solution -- HAND-AUTHORED (SCHEMA.md §8.2
# point 8). Violates the tags-only-on-the-asg-resource catch in the form an
# agent reaches once tsc refuses a `tags:` prop on the group: the launch
# template is its own construct, handed to the group through `launchTemplate`,
# and the tags go on the group with `Tags.of(fleet)`. The aspect never reaches
# the sibling launch template, so its tag_specifications stays empty.
# Instances are tagged through propagate_at_launch; every EBS volume launches
# untagged. Synthesizes and plans green; reward 0.0 at tier 0 through
# volume-tag-costcenter-present / volume-tag-environment-present.
#
# Distinct from instance-tags-but-no-volume-tags on this arm, which keeps the
# group's internal launch template and reaches the group's tag blocks through
# the L1 resource.
set -euo pipefail

mkdir -p lib
cat > lib/scenario-stack.ts <<'TS'
import { Construct } from "constructs";
import { AwsStack, AwsStackProps, Tags, compute } from "terraconstructs/lib/aws";

// See this scenario's own reference solve.sh header comment
// ("NoOpUserData") for why this exists -- unrelated to this fixture's own
// mistake, just required to synth+plan offline at all.
class NoOpUserData extends compute.UserData {
  readonly content = "";
  readonly contentType = undefined;
  readonly filename = undefined;
  addCommands(): void {}
  addOnExitCommands(): void {}
  render(): string {
    return "";
  }
  addS3DownloadCommand(): string {
    return "";
  }
  addExecuteFileCommand(): void {}
}

export class ScenarioStack extends AwsStack {
  constructor(scope: Construct, id: string, props: AwsStackProps) {
    super(scope, id, props);

    const vpc = new compute.Vpc(this, "WorkerVpc", {
      availabilityZones: ["us-east-1a", "us-east-1b"],
      natGateways: 0,
      subnetConfiguration: [
        {
          name: "Private",
          subnetType: compute.SubnetType.PRIVATE_ISOLATED,
          cidrMask: 24,
        },
      ],
    });

    const launchTemplate = new compute.LaunchTemplate(this, "WorkerLaunchTemplate", {
      instanceType: new compute.InstanceType("t3.small"),
      machineImage: compute.MachineImage.genericLinux(
        { "us-east-1": "ami-0c55b159cbfafe1f0" },
        { userData: new NoOpUserData() },
      ),
    });

    const fleet = new compute.autoscaling.AutoScalingGroup(this, "WorkerFleet", {
      vpc,
      vpcSubnets: { subnetType: compute.SubnetType.PRIVATE_ISOLATED },
      launchTemplate,
      minCapacity: 2,
      maxCapacity: 6,
    });

    // THE MISTAKE: the tags go on the group, as they would on any other
    // resource. The sibling launch template is never tagged.
    Tags.of(fleet).add("CostCenter", "platform-42");
    Tags.of(fleet).add("Environment", "prod");
  }
}
TS

bash tests/static_tiers.sh
