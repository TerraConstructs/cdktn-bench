// Event processor whose logs are kept for 30 days and cleaned up with the stack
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
