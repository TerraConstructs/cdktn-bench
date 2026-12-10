#!/usr/bin/env node
import "source-map-support/register";
import * as cdk from "aws-cdk-lib";
import { ScenarioStack } from "../lib/scenario-stack";

/**
 * CDK app entrypoint; do not edit. The stack's resources are defined
 * in lib/scenario-stack.ts.
 *
 * No `env` is set, so the stack is environment-agnostic and
 * `cdk synth --no-lookups` needs no AWS credentials. `cdk deploy` uses
 * the account's standard CDK bootstrap roles.
 */
const app = new cdk.App();

new ScenarioStack(app, "ScenarioStack", {
  description: "Event processor whose logs are kept for 30 days and cleaned up with the stack",
});
