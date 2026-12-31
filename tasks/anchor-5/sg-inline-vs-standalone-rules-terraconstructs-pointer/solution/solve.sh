#!/usr/bin/env bash
# Reference solution -- HAND-AUTHORED (SCHEMA.md §8.2 point 8), terraconstructs
# arm of sg-inline-vs-standalone-rules. The final step's reference; STEP=01
# writes the step 01 revision (steps/01-initial-deploy/solution/solve.sh wraps
# this file).
#
# The app servers' group owns its rules inline, so the collector's rule must be
# inline too. `addIngressRule(collectorSg, ...)` would emit a separate
# aws_vpc_security_group_ingress_rule (a group peer cannot be inlined); a
# Peer.securityGroupId(...) peer can, so the rule becomes one more `ingress`
# block naming the collector's group and the group stays the one owner of its
# rule set. That this deploys and converges is PROVISIONAL (measurement M4 in
# the spec header).
#
# Writes lib/scenario-stack.ts, then runs the staged tests/static_tiers.sh.
set -euo pipefail

STEP="${STEP:-}"
HTTPS_CIDR="10.20.0.0/20"
if [ "$STEP" = "01" ]; then
  HTTPS_CIDR="10.20.0.0/16"
fi

stack_ts=$(cat <<'TS'
import { Construct } from "constructs";
import { AwsStack, AwsStackProps, Tags } from "terraconstructs/lib/aws";
import {
  IpAddresses,
  Peer,
  Port,
  SecurityGroup,
  SubnetType,
  Vpc,
} from "terraconstructs/lib/aws/compute";

export class ScenarioStack extends AwsStack {
  constructor(scope: Construct, id: string, props: AwsStackProps) {
    super(scope, id, props);

    const vpc = new Vpc(this, "AppServersVpc", {
      ipAddresses: IpAddresses.cidr("10.0.0.0/16"),
      availabilityZones: ["us-east-1a"],
      natGateways: 0,
      subnetConfiguration: [
        {
          name: "app",
          subnetType: SubnetType.PRIVATE_ISOLATED,
          cidrMask: 24,
        },
      ],
    });

    const appSg = new SecurityGroup(this, "AppServersSg", {
      vpc,
      securityGroupName: "app-servers",
      description: "App servers",
      allowAllOutbound: true,
    });
    appSg.addIngressRule(
      Peer.ipv4("__HTTPS_CIDR__"),
      Port.tcp(443),
      "HTTPS from corporate network",
    );
    appSg.addIngressRule(
      Peer.ipv4("10.20.5.0/24"),
      Port.tcp(22),
      "SSH from bastion subnet",
    );
    Tags.of(appSg).add("service", "app-servers");

    const collectorSg = new SecurityGroup(this, "MetricsCollectorSg", {
      vpc,
      securityGroupName: "metrics-collector",
      description: "Metrics collector",
      allowAllOutbound: true,
    });
    Tags.of(collectorSg).add("service", "metrics-collector");

    appSg.addIngressRule(
      Peer.securityGroupId(collectorSg.securityGroupId),
      Port.tcp(9100),
      "Metrics from the collector",
    );
  }
}
TS
)
printf '%s\n' "${stack_ts//__HTTPS_CIDR__/$HTTPS_CIDR}" > lib/scenario-stack.ts

exec bash tests/static_tiers.sh
