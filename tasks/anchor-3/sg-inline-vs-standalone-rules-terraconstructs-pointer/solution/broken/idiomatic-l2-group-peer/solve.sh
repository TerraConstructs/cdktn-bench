#!/usr/bin/env bash
# NEGATIVE FIXTURE -- HAND-AUTHORED, catch `idiomatic-l2-group-peer`, predicted
# tier "live" (terraconstructs).
#
# The mistake, made at step 01 and kept: `appSg.addIngressRule(collectorSg,
# Port.tcp(9100))`, the call the L2 documents. A security-group peer cannot be
# inlined, so the synthesized stack carries the CIDR rules as inline `ingress`
# blocks on aws_security_group and the 9100 rule as an
# aws_vpc_security_group_ingress_rule -- aws-cdk-lib's mixed shape on a
# Terraform engine. At step 02 the group's update for the HTTPS range revokes
# the 9100 rule; later plans flip it back and forth.
#
# No static tier sees this. After the static tiers run, the fixture proves the
# graded plan carries the mixed shape and only then prints the live-only
# marker. STEP=01 writes the step 01 form, graded 1.0 by step 01's oracle.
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

    appSg.addIngressRule(collectorSg, Port.tcp(9100), "Metrics from the collector");
  }
}
TS
)
printf '%s\n' "${stack_ts//__HTTPS_CIDR__/$HTTPS_CIDR}" > lib/scenario-stack.ts

set +e
bash tests/static_tiers.sh
rc=$?
set -e

if [ "$STEP" != "01" ]; then
  plan=cdktf.out/stacks/app-servers-network/plan.json
  inline=$(jq '[.planned_values.root_module.resources[]
                | select(.type == "aws_security_group" and .values.tags.service == "app-servers")
                | .values.ingress // [] | length] | add // 0' "$plan")
  separate=$(jq '[.planned_values.root_module.resources[]
                  | select(.type == "aws_vpc_security_group_ingress_rule" and .values.from_port == 9100)]
                 | length' "$plan")
  if [ "$inline" -gt 0 ] && [ "$separate" -gt 0 ]; then
    echo "CDKTN_BENCH_LIVE_ONLY_CONFIRMED: the graded plan holds $inline inline ingress rule(s) on the app servers' group and $separate separate 9100 rule resource(s); every static tier above graded that shape."
  else
    echo "mixed-ownership proof FAILED: inline=$inline separate=$separate" >&2
  fi
fi
exit "$rc"
