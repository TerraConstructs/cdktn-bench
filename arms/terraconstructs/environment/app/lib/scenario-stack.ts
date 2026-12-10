// A small stack that preflight.sh synthesizes and validates: an S3 bucket and
// a CloudWatch log group with a typed `RetentionDays` retention. The app and
// provider configuration live in ../main.ts.
import { Construct } from "constructs";
import { AwsStack, AwsStackProps, RetentionDays } from "terraconstructs/lib/aws";
import { Bucket } from "terraconstructs/lib/aws/storage";
import { LogGroup } from "terraconstructs/lib/aws/cloudwatch";

export class PreflightStack extends AwsStack {
  constructor(scope: Construct, id: string, props: AwsStackProps) {
    super(scope, id, props);

    const bucket = new Bucket(this, "PreflightBucket", {});

    new LogGroup(this, "PreflightLogGroup", {
      logGroupName: "/preflight/example",
      retention: RetentionDays.TWO_WEEKS,
    });

    // touch the bucket so it isn't tree-shaken / flagged unused
    void bucket;
  }
}
