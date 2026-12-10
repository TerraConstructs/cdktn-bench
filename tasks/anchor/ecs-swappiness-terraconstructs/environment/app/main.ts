// ECS EC2 task definition: tuned container memory swappiness
//
// App and provider configuration; do not edit. The stack's resources
// are defined in lib/scenario-stack.ts.
import { App } from "cdktn";
import { ScenarioStack } from "./lib/scenario-stack";

const app = new App();
new ScenarioStack(app, "main-stack", {
  environmentName: "platform",
  gridUUID: "main-stack",
  providerConfig: {
    region: "us-east-1",
  },
});
app.synth();
