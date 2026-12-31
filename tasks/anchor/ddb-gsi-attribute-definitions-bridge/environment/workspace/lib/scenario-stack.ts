import * as cdk from "aws-cdk-lib";
import { Construct } from "constructs";

/**
 * Orders table with a per-customer query index
 *
 * The stack's resources. The app entrypoint is bin/app.ts.
 */
export class ScenarioStack extends cdk.Stack {
  constructor(scope: Construct, id: string, props?: cdk.StackProps) {
    super(scope, id, props);
  }
}
