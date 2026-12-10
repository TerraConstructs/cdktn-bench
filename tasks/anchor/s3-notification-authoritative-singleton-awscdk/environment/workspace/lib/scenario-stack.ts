import * as cdk from "aws-cdk-lib";
import { Construct } from "constructs";

/**
 * Media bucket that triggers processing on upload and audits deletes
 *
 * The stack's resources. The app entrypoint is bin/app.ts.
 */
export class ScenarioStack extends cdk.Stack {
  constructor(scope: Construct, id: string, props?: cdk.StackProps) {
    super(scope, id, props);
  }
}
