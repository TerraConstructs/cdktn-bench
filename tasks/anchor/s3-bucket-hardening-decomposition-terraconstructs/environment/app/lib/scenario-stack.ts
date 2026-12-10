// Document archive bucket with versioning, KMS encryption, TLS-only access and no public access
//
// The stack's resources. The app and provider configuration live in
// ../main.ts.
import { Construct } from "constructs";
import { AwsStack, AwsStackProps } from "terraconstructs/lib/aws";

export class ScenarioStack extends AwsStack {
  constructor(scope: Construct, id: string, props: AwsStackProps) {
    super(scope, id, props);
  }
}
