#!/usr/bin/env bash
# Reference solution -- HAND-AUTHORED (SCHEMA.md §8.2 point 8), awscdk arm of
# sg-inline-vs-standalone-rules. The final step's reference; STEP=01 writes the
# step 01 revision (steps/01-initial-deploy/solution/solve.sh wraps this file).
#
# The idiomatic call: `appSg.addIngressRule(collectorSg, Port.tcp(9100))`. A
# security-group peer cannot be inlined, so the template carries the CIDR rules
# inline on AWS::EC2::SecurityGroup and the 9100 rule as a separate
# AWS::EC2::SecurityGroupIngress -- the mixed shape that bites on Terraform.
# Predicted correct here because CloudFormation reconciles the inline list
# against the previous template, not the account (PROVISIONAL, measurement M1
# in the spec header). If M1 shows otherwise, this shape becomes the awscdk
# fixture of idiomatic-l2-group-peer and the reference inlines the rule with
# ec2.Peer.securityGroupId(collectorSg.securityGroupId).
#
# Writes lib/scenario-stack.ts, then runs the staged tests/static_tiers.sh.
set -euo pipefail

STEP="${STEP:-}"
HTTPS_CIDR="10.20.0.0/20"
if [ "$STEP" = "01" ]; then
  HTTPS_CIDR="10.20.0.0/16"
fi

stack_ts=$(cat <<'TS'
import * as cdk from "aws-cdk-lib";
import * as ec2 from "aws-cdk-lib/aws-ec2";
import { Construct } from "constructs";

export class ScenarioStack extends cdk.Stack {
  constructor(scope: Construct, id: string, props?: cdk.StackProps) {
    super(scope, id, props);

    const vpc = new ec2.Vpc(this, "AppServersVpc", {
      ipAddresses: ec2.IpAddresses.cidr("10.0.0.0/16"),
      maxAzs: 1,
      natGateways: 0,
      restrictDefaultSecurityGroup: false,
      subnetConfiguration: [
        {
          name: "app",
          subnetType: ec2.SubnetType.PRIVATE_ISOLATED,
          cidrMask: 24,
        },
      ],
    });

    const appSg = new ec2.SecurityGroup(this, "AppServersSg", {
      vpc,
      description: "App servers",
      allowAllOutbound: true,
    });
    appSg.addIngressRule(
      ec2.Peer.ipv4("__HTTPS_CIDR__"),
      ec2.Port.tcp(443),
      "HTTPS from corporate network",
    );
    appSg.addIngressRule(
      ec2.Peer.ipv4("10.20.5.0/24"),
      ec2.Port.tcp(22),
      "SSH from bastion subnet",
    );
    cdk.Tags.of(appSg).add("service", "app-servers");

    const collectorSg = new ec2.SecurityGroup(this, "MetricsCollectorSg", {
      vpc,
      description: "Metrics collector",
      allowAllOutbound: true,
    });
    cdk.Tags.of(collectorSg).add("service", "metrics-collector");

    appSg.addIngressRule(collectorSg, ec2.Port.tcp(9100), "Metrics from the collector");
  }
}
TS
)
printf '%s\n' "${stack_ts//__HTTPS_CIDR__/$HTTPS_CIDR}" > lib/scenario-stack.ts

exec bash tests/static_tiers.sh
