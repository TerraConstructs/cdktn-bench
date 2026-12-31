import * as cdk from "aws-cdk-lib";
import { Construct } from "constructs";

/**
 * S3 upload triggers Lambda; log group retains 10 days
 *
 * The stack's resources. The app entrypoint is bin/app.ts.
 */
export class ScenarioStack extends cdk.Stack {
  constructor(scope: Construct, id: string, props?: cdk.StackProps) {
    super(scope, id, props);
  }
}
