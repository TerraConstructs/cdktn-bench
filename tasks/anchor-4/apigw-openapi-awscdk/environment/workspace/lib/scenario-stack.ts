import * as cdk from "aws-cdk-lib";
import { Construct } from "constructs";

/**
 * Widgets REST API on API Gateway, one Lambda function per route
 *
 * The stack's resources. The app entrypoint is bin/app.ts.
 */
export class ScenarioStack extends cdk.Stack {
  constructor(scope: Construct, id: string, props?: cdk.StackProps) {
    super(scope, id, props);
  }
}
