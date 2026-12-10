import * as cdk from "aws-cdk-lib";
import { Construct } from "constructs";

/**
 * API Gateway REST API from an OpenAPI spec, with per-route Lambda integrations
 *
 * The stack's resources. The app entrypoint is bin/app.ts.
 */
export class ScenarioStack extends cdk.Stack {
  constructor(scope: Construct, id: string, props?: cdk.StackProps) {
    super(scope, id, props);
  }
}
