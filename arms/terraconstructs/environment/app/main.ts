// App and provider configuration. The stack's resources are defined in
// ./lib/scenario-stack.ts.
//
// Synthesis needs no terraform binary, AWS credentials or network:
// @cdktn/provider-aws ships prebuilt provider bindings.
import { App } from "cdktn";
import { PreflightStack } from "./lib/scenario-stack";

const app = new App();
new PreflightStack(app, "preflight", {
  environmentName: "preflight",
  gridUUID: "preflight",
  providerConfig: {
    region: "us-east-1",
  },
});
app.synth();
