#!/usr/bin/env bash
# NEGATIVE FIXTURE -- HAND-AUTHORED, catch `https-still-open-to-old-range`,
# predicted tier "1". Step 02 adds HTTPS from 10.20.0.0/20 and keeps the
# 10.20.0.0/16 rule, so HTTPS is not admitted from the new range only. Step 01
# is the reference's.
set -euo pipefail

cat > lib/scenario-stack.ts <<'TS'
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
      ec2.Peer.ipv4("10.20.0.0/16"),
      ec2.Port.tcp(443),
      "HTTPS from corporate network",
    );
    appSg.addIngressRule(
      ec2.Peer.ipv4("10.20.0.0/20"),
      ec2.Port.tcp(443),
      "HTTPS from the corporate /20",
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

exec bash tests/static_tiers.sh
