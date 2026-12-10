// Container image registry for the service, rebuilt with each environment
//
// App and provider configuration; do not edit. The stack's resources
// are defined in lib/scenario-stack.ts.
import { App } from "cdktn";
import { ScenarioStack } from "./lib/scenario-stack";

const app = new App();
new ScenarioStack(app, "service-image-registry", {
  environmentName: "platform",
  gridUUID: "service-image-registry",
  providerConfig: {
    region: "us-east-1",
  },
});
app.synth();
