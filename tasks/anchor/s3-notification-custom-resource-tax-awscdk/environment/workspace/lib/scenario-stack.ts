import * as cdk from "aws-cdk-lib";
import { Construct } from "constructs";

/**
 * Claims intake bucket that notifies the processor, with no extra compute in the stack
 *
 * The stack's resources. The app entrypoint is bin/app.ts.
 */
export class ScenarioStack extends cdk.Stack {
  constructor(scope: Construct, id: string, props?: cdk.StackProps) {
    super(scope, id, props);
  }
}
