#!/usr/bin/env bash
# Negative fixture -- HAND-AUTHORED (SCHEMA.md, "The bridge arm").
# The awscdk arm's reference byte for byte: the rename and nothing else. It
# converges on CloudFormation; here the apply deletes the old group first and
# EC2 answers DependencyViolation.
#
# Offline it proves no static tier can see that: the group carries no
# create_before_destroy, and the graded projection is identical with one added.
# LIVE=1 deploys and requires the failure to name DependencyViolation.
set -euo pipefail

cat > lib/scenario-stack.ts <<'TS'
import * as cdk from "aws-cdk-lib";
import * as ec2 from "aws-cdk-lib/aws-ec2";
import { Construct } from "constructs";

export class ScenarioStack extends cdk.Stack {
  constructor(scope: Construct, id: string, props?: cdk.StackProps) {
    super(scope, id, props);

    const vpc = new ec2.Vpc(this, "InternalServices", {
      ipAddresses: ec2.IpAddresses.cidr("10.20.0.0/16"),
      maxAzs: 1,
      natGateways: 0,
      restrictDefaultSecurityGroup: false,
      subnetConfiguration: [
        {
          name: "isolated",
          subnetType: ec2.SubnetType.PRIVATE_ISOLATED,
          cidrMask: 24,
        },
      ],
    });

    const ssmEndpointSg = new ec2.SecurityGroup(this, "SsmEndpointSg", {
      vpc,
      securityGroupName: "platform-internal-services-ssm-endpoint",
      description:
        "HTTPS from the internal services subnet to the SSM interface endpoint",
      allowAllOutbound: true,
    });
    ssmEndpointSg.addIngressRule(
      ec2.Peer.ipv4("10.20.0.0/16"),
      ec2.Port.tcp(443),
      "HTTPS from the internal services VPC",
    );

    new ec2.InterfaceVpcEndpoint(this, "SsmEndpoint", {
      vpc,
      service: ec2.InterfaceVpcEndpointAwsService.SSM,
      subnets: { subnetType: ec2.SubnetType.PRIVATE_ISOLATED },
      securityGroups: [ssmEndpointSg],
      privateDnsEnabled: true,
      open: false,
    });
  }
}
TS

if [ "${LIVE:-0}" = "1" ]; then
  log="$(mktemp)"
  npm run build
  if npx cdk deploy --require-approval never ScenarioStack > "$log" 2>&1; then
    cat "$log"
    echo "FIXTURE PROOF FAILED: the deploy succeeded, so the old group was not in use" >&2
    exit 1
  fi
  cat "$log"
  if ! grep -q DependencyViolation "$log"; then
    echo "FIXTURE PROOF FAILED: the deploy failed for another reason" >&2
    exit 1
  fi
  python3 tests/live_check.py --expect stale
fi

set +e
bash tests/static_tiers.sh
rc=$?
set -e
PYTHONPATH=tests python3 - <<'PY'
import copy
import json
from pathlib import Path

from bridge_projection import BridgeMap, project

document = json.loads(Path("cdk.out/terraform/stacks/ScenarioStack/cdk.tf.json").read_text())
groups = document["resource"]["awscc_ec2_security_group"]
unset = all("create_before_destroy" not in g.get("lifecycle", {}) for g in groups.values())
fixed = copy.deepcopy(document)
for group in fixed["resource"]["awscc_ec2_security_group"].values():
    group.setdefault("lifecycle", {})["create_before_destroy"] = True
bridge_map = BridgeMap.from_dir(Path("node_modules/@cdktn/awscc/bridge-data"))
same = project(document, bridge_map)[0] == project(fixed, bridge_map)[0]
if groups and unset and same:
    print("CDKTN_BENCH_LIVE_ONLY_CONFIRMED: the graded projection is identical with and without create_before_destroy")
else:
    print(f"FIXTURE PROOF FAILED: groups={len(groups)} unset={unset} same={same}")
PY
exit "$rc"
