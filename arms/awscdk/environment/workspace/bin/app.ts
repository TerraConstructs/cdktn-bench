#!/usr/bin/env node
import "source-map-support/register";
import * as cdk from "aws-cdk-lib";
import { ExampleStack } from "../lib/example-stack";

/**
 * CDK app entrypoint. The stack's resources are defined in lib/.
 *
 * No `env` is set, so the stack is environment-agnostic and
 * `cdk synth --no-lookups` needs no AWS credentials.
 */
const app = new cdk.App();

new ExampleStack(app, "ExampleStack", {
  description: "Example stack",
});
