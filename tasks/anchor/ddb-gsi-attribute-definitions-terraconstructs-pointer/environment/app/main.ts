// Orders table with a per-customer query index
//
// App and provider configuration; do not edit. The stack's resources
// are defined in lib/scenario-stack.ts.
import { App } from "cdktn";
import { ScenarioStack } from "./lib/scenario-stack";

const app = new App();
new ScenarioStack(app, "orders-table", {
  environmentName: "platform",
  gridUUID: "orders-table",
  providerConfig: {
    region: "us-east-1",
  },
});
app.synth();
