// Two service roles that share the same managed policies
//
// App and provider configuration; do not edit. The stack's resources
// are defined in lib/scenario-stack.ts.
import { App } from "cdktn";
import { ScenarioStack } from "./lib/scenario-stack";

const app = new App();
new ScenarioStack(app, "batch-service-roles", {
  environmentName: "platform",
  gridUUID: "batch-service-roles",
  providerConfig: {
    region: "us-east-1",
  },
});
app.synth();
