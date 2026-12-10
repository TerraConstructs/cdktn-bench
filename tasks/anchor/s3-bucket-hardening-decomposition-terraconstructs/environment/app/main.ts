// Document archive bucket with versioning, KMS encryption, TLS-only access and no public access
//
// App and provider configuration; do not edit. The stack's resources
// are defined in lib/scenario-stack.ts.
import { App } from "cdktn";
import { ScenarioStack } from "./lib/scenario-stack";

const app = new App();
new ScenarioStack(app, "document-archive", {
  environmentName: "platform",
  gridUUID: "document-archive",
  providerConfig: {
    region: "us-east-1",
  },
});
app.synth();
