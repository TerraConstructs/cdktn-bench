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
      ec2.Peer.ipv4("10.20.5.0/24"),
      ec2.Port.tcp(22),
      "SSH from bastion subnet",
    );
    cdk.Tags.of(appSg).add("service", "app-servers");
  }
}
