// Widgets REST API on API Gateway, one Lambda function per route
//
// App and provider configuration; do not edit. The stack's resources
// are defined in lib/scenario-stack.ts.
import { App } from "cdktn";
import { ScenarioStack } from "./lib/scenario-stack";

const app = new App();
new ScenarioStack(app, "widgets-api", {
  environmentName: "platform",
  gridUUID: "widgets-api",
  providerConfig: {
    region: "us-east-1",
  },
});
app.synth();
