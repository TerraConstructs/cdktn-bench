import * as cdk from "aws-cdk-lib";
import { Construct } from "constructs";

/**
 * Step Functions order-batch transform (JSONata query language)
 *
 * The stack's resources. The app entrypoint is bin/app.ts.
 */
export class ScenarioStack extends cdk.Stack {
  constructor(scope: Construct, id: string, props?: cdk.StackProps) {
    super(scope, id, props);
  }
}
