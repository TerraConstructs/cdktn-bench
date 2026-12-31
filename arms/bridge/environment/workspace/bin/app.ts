#!/usr/bin/env node
import "source-map-support/register";
import { CdktnSynthesisBackend } from "@cdktn/awscdk-backend";
import * as cdk from "aws-cdk-lib";
import { LocalBackend } from "cdktn";
import { ExampleStack } from "../lib/example-stack";

/**
 * App and provider configuration; do not edit. The stack's resources are
 * defined in lib/.
 *
 * No `env` is set, so the stack is environment-agnostic and
 * `cdk synth --no-lookups` needs no AWS credentials.
 */
const app = new cdk.App({
  synthesisBackendBeta1: new CdktnSynthesisBackend({
    region: "us-east-1",
    backend: (tf) => new LocalBackend(tf, {}),
  }),
});

new ExampleStack(app, "ExampleStack", {
  description: "Example stack",
});
