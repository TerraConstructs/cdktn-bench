// Event processor whose logs are kept for 30 days and cleaned up with the stack
//
// App and provider configuration; do not edit. The stack's resources
// are defined in lib/scenario-stack.ts.
import { App } from "cdktn";
import { ScenarioStack } from "./lib/scenario-stack";

const app = new App();
new ScenarioStack(app, "event-processor", {
  environmentName: "platform",
  gridUUID: "event-processor",
  providerConfig: {
    region: "us-east-1",
  },
});
app.synth();
