#!/usr/bin/env bash
# Negative fixture -- HAND-AUTHORED (SCHEMA.md, "The bridge arm").
# lib/scenario-stack.ts is the awscdk arm's fixture byte for byte: a raw override puts
# Swappiness in the right place without MaxSwap, which the typed construct cannot
# emit. Tier 0 passes; caught at tier 1. The only fixture on this arm that
# exercises the policy's deny rule.
set -euo pipefail

mkdir -p lib
cat > lib/scenario-stack.ts <<'TS'
import * as cdk from "aws-cdk-lib";
import { Construct } from "constructs";
import * as ecs from "aws-cdk-lib/aws-ecs";

export class ScenarioStack extends cdk.Stack {
  constructor(scope: Construct, id: string, props?: cdk.StackProps) {
    super(scope, id, props);

    const taskDefinition = new ecs.Ec2TaskDefinition(this, "TaskDef");

    taskDefinition.addContainer("App", {
      image: ecs.ContainerImage.fromRegistry("public.ecr.aws/docker/library/nginx:latest"),
      memoryLimitMiB: 256,
      // No linuxParameters here -- the typed construct's own silent-drop
      // logic would erase Swappiness the moment maxSwap is unset, which is
      // exactly the shape the OTHER swappiness-requires-maxswap fixture
      // already covers at tier 0. This fixture instead forces the raw
      // property in directly below, bypassing that logic entirely.
    });

    // Force Swappiness into the template with NO MaxSwap alongside it --
    // the shape the typed API can never itself produce.
    const cfnTaskDef = taskDefinition.node.defaultChild as ecs.CfnTaskDefinition;
    cfnTaskDef.addOverride("Properties.ContainerDefinitions.0.LinuxParameters", {
      Swappiness: 42,
    });
  }
}
TS

bash tests/static_tiers.sh
