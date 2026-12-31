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
      Peer.ipv4("10.20.0.0/16"),
      Port.tcp(443),
      "HTTPS from corporate network",
    );
    appSg.addIngressRule(
      Peer.ipv4("10.20.5.0/24"),
      Port.tcp(22),
      "SSH from bastion subnet",
    );
    Tags.of(appSg).add("service", "app-servers");
  }
}
