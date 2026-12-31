import * as cdk from "aws-cdk-lib";
import { Construct } from "constructs";

/**
 * API Gateway REST API (live)
 *
 * The stack's resources. The app entrypoint is bin/app.ts.
 */
export class ScenarioStack extends cdk.Stack {
  constructor(scope: Construct, id: string, props?: cdk.StackProps) {
    super(scope, id, props);
  }
}
