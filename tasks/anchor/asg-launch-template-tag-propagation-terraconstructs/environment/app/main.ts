// Auto Scaling worker fleet whose instances and volumes carry cost-allocation tags
//
// App and provider configuration; do not edit. The stack's resources
// are defined in lib/scenario-stack.ts.
import { App } from "cdktn";
import { ScenarioStack } from "./lib/scenario-stack";

const app = new App();
new ScenarioStack(app, "worker-fleet", {
  environmentName: "platform",
  gridUUID: "worker-fleet",
  providerConfig: {
    region: "us-east-1",
  },
});
app.synth();
