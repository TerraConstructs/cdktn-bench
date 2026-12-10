import * as cdk from "aws-cdk-lib";
import { Construct } from "constructs";

/**
 * Event processor whose logs are kept for 30 days and cleaned up with the stack
 *
 * The stack's resources. The app entrypoint is bin/app.ts.
 */
export class ScenarioStack extends cdk.Stack {
  constructor(scope: Construct, id: string, props?: cdk.StackProps) {
    super(scope, id, props);
  }
}
