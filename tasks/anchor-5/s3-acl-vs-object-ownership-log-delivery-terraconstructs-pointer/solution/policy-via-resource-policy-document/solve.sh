#!/usr/bin/env bash
# ALTERNATE REFERENCE -- HAND-AUTHORED, scenario
# `s3-acl-vs-object-ownership-log-delivery` (BROWNFIELD). Required to score 1.0
# by `make falsifiability` alongside `solution/solve.sh`.
#
# THE SHAPE: the grant goes through terraconstructs' own L2,
# `IBucket.addToResourcePolicy`, so cdktn emits a
# `data "aws_iam_policy_document"` and the bucket policy's `policy` argument
# is the JSON-syntax string `"${data.aws_iam_policy_document.X.json}"` -- a
# reference, not a document. The oracle must read the statement one hop out
# (or from planned_values, when the plan already knows it) and accept it.
#
# THE PRINCIPAL IS A LITERAL on purpose: terraconstructs' `ServicePrincipal`
# resolves `logging.s3.amazonaws.com` through `data "aws_service_principal"`
# to `logging.s3.amazonaws.com.<region>.amazonaws.com`, which S3 log delivery
# does not accept. A live trial reached this exact code and passed every live
# check; the small `PrincipalBase` subclass below is how it emits the literal.
#
# Same rollout as `solution/solve.sh`: LIVE=1 resets the ACL in a first
# deploy, then deploys this answer.
set -euo pipefail

LIVE="${LIVE:-0}"

mkdir -p lib

# ROLLOUT STEP 1 ONLY -- never graded. Ownership stays `ObjectWriter`, so
# `PutBucketAcl` is still legal; this apply clears the log-delivery group grant
# out of the account so step 2's `PutBucketOwnershipControls` is allowed.
write_acl_reset() {
  cat > lib/scenario-stack.ts <<'TS'
import {
  s3BucketAcl,
  s3BucketLogging,
  s3BucketOwnershipControls,
} from "@cdktn/provider-aws";
import { Construct } from "constructs";
import { AwsStack, AwsStackProps } from "terraconstructs/lib/aws";
import { Bucket } from "terraconstructs/lib/aws/storage";

export class ScenarioStack extends AwsStack {
  constructor(scope: Construct, id: string, props: AwsStackProps) {
    super(scope, id, props);

    const accessLogs = new Bucket(this, "AccessLogs", {
      bucketName: `harbrook-application-storage-access-logs-${this.account}`,
      forceDestroy: true,
    });

    const accessLogsOwnership =
      new s3BucketOwnershipControls.S3BucketOwnershipControls(
        this,
        "AccessLogsOwnership",
        {
          bucket: accessLogs.bucketName,
          rule: { objectOwnership: "ObjectWriter" },
        },
      );

    new s3BucketAcl.S3BucketAcl(this, "AccessLogsAcl", {
      bucket: accessLogs.bucketName,
      acl: "private",
      dependsOn: [accessLogsOwnership],
    });

    const appData = new Bucket(this, "AppData", {
      bucketName: `harbrook-application-storage-app-data-${this.account}`,
      forceDestroy: true,
    });

    new s3BucketLogging.S3BucketLoggingA(this, "AppDataLogging", {
      bucket: appData.bucketName,
      targetBucket: accessLogs.bucketName,
      targetPrefix: "app-data/",
    });
  }
}
TS
}

# THE GRADED ANSWER.
write_solution() {
  cat > lib/scenario-stack.ts <<'TS'
import {
  s3BucketLogging,
  s3BucketOwnershipControls,
} from "@cdktn/provider-aws";
import { Construct } from "constructs";
import { AwsStack, AwsStackProps } from "terraconstructs/lib/aws";
import * as iam from "terraconstructs/lib/aws/iam";
import { Bucket } from "terraconstructs/lib/aws/storage";

class LiteralServicePrincipal extends iam.PrincipalBase {
  constructor(private readonly service: string) {
    super();
  }
  get policyFragment(): iam.PrincipalPolicyFragment {
    return new iam.PrincipalPolicyFragment([
      { type: iam.PrincipalType.SERVICE, identifiers: [this.service] },
    ]);
  }
  dedupeString(): string | undefined {
    return `ServicePrincipal:${this.service}`;
  }
}

export class ScenarioStack extends AwsStack {
  constructor(scope: Construct, id: string, props: AwsStackProps) {
    super(scope, id, props);

    const accessLogs = new Bucket(this, "AccessLogs", {
      bucketName: `harbrook-application-storage-access-logs-${this.account}`,
      forceDestroy: true,
    });

    new s3BucketOwnershipControls.S3BucketOwnershipControls(
      this,
      "AccessLogsOwnership",
      {
        bucket: accessLogs.bucketName,
        rule: { objectOwnership: "BucketOwnerEnforced" },
      },
    );

    const appData = new Bucket(this, "AppData", {
      bucketName: `harbrook-application-storage-app-data-${this.account}`,
      forceDestroy: true,
    });

    const logDeliveryStatement = new iam.PolicyStatement({
      sid: "S3ServerAccessLogsPolicy",
      actions: ["s3:PutObject"],
      resources: [accessLogs.arnForObjects("app-data/*")],
    });
    logDeliveryStatement.addPrincipals(
      new LiteralServicePrincipal("logging.s3.amazonaws.com"),
    );
    logDeliveryStatement.addAccountCondition(this.account);
    logDeliveryStatement.addCondition({
      test: "ArnLike",
      variable: "aws:SourceArn",
      values: [appData.bucketArn],
    });
    accessLogs.addToResourcePolicy(logDeliveryStatement);

    new s3BucketLogging.S3BucketLoggingA(this, "AppDataLogging", {
      bucket: appData.bucketName,
      targetBucket: accessLogs.bucketName,
      targetPrefix: "app-data/",
    });
  }
}
TS
}

if [ "$LIVE" = "1" ]; then
  echo "== LIVE step 1/2: reset the destination bucket's ACL while ACLs are still enabled =="
  write_acl_reset
  npx tsc -p tsconfig.json
  npx cdktn deploy --auto-approve application-storage
fi

write_solution

if [ "$LIVE" = "1" ]; then
  echo "== LIVE step 2/2: disable ACLs and carry the grant on a bucket policy =="
  npx tsc -p tsconfig.json
  npx cdktn deploy --auto-approve application-storage
  python3 tests/live_check.py --expect ok
fi

exec bash tests/static_tiers.sh
