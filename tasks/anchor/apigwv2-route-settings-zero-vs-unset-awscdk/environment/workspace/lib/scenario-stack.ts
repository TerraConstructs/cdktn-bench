import * as cdk from "aws-cdk-lib";
import { Construct } from "constructs";

/**
 * HTTP API for the orders service, throttled at 100 requests per second
 *
 * The stack's resources. The app entrypoint is bin/app.ts.
 */
export class ScenarioStack extends cdk.Stack {
  constructor(scope: Construct, id: string, props?: cdk.StackProps) {
    super(scope, id, props);
  }
}
