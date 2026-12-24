// Reports archive bucket
//
// App and provider configuration; do not edit. The stack's resources
// are defined in lib/scenario-stack.ts.
import { App } from "cdktn";
import { ScenarioStack } from "./lib/scenario-stack";

const app = new App();
new ScenarioStack(app, "reports-archive", {
  environmentName: "platform",
  gridUUID: "reports-archive",
  providerConfig: {
    region: "us-east-1",
  },
});
app.synth();
