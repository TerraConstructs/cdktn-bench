// Artifact bucket writable only by the pipeline identity that deploys it
//
// App and provider configuration; do not edit. The stack's resources
// are defined in lib/scenario-stack.ts.
import { App } from "cdktn";
import { ScenarioStack } from "./lib/scenario-stack";

const app = new App();
new ScenarioStack(app, "release-artifact-store", {
  environmentName: "platform",
  gridUUID: "release-artifact-store",
  providerConfig: {
    region: "us-east-1",
  },
});
app.synth();
