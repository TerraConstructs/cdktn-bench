// Media bucket that triggers processing on upload and audits deletes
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
