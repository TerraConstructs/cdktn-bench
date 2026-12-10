// Claims intake bucket that notifies the processor, with no extra compute in the stack
//
// App and provider configuration; do not edit. The stack's resources
// are defined in lib/scenario-stack.ts.
import { App } from "cdktn";
import { ScenarioStack } from "./lib/scenario-stack";

const app = new App();
new ScenarioStack(app, "claims-intake", {
  environmentName: "platform",
  gridUUID: "claims-intake",
  providerConfig: {
    region: "us-east-1",
  },
});
app.synth();
