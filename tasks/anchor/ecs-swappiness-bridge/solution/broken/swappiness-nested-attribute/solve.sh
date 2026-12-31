#!/usr/bin/env bash
# Negative fixture -- HAND-AUTHORED (SCHEMA.md, "The bridge arm").
# lib/scenario-stack.ts is the awscdk arm's fixture byte for byte: Swappiness is forced
# beside the container's Name and Image, not inside LinuxParameters. Caught at
# tier 0 by the synth step: the backend refuses a property CloudFormation does not
# define at that level.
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
      linuxParameters: new ecs.LinuxParameters(this, "LinuxParams", {
        maxSwap: cdk.Size.mebibytes(256),
      }),
    });

    // Mis-nested on purpose: Swappiness as a sibling of Name/Image/Memory,
    // not inside LinuxParameters.
    const cfnTaskDef = taskDefinition.node.defaultChild as ecs.CfnTaskDefinition;
    cfnTaskDef.addOverride("Properties.ContainerDefinitions.0.Swappiness", 42);
  }
}
TS

bash tests/static_tiers.sh
