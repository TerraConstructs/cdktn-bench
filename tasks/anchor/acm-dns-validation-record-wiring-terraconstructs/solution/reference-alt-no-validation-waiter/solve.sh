#!/usr/bin/env bash
# Alternate reference solution -- HAND-AUTHORED, on this arm's L1 resources
# (the L2 `edge.PublicCertificate` always declares the waiter). Both DNS
# validation records live in the created zone, one per validated name, and no
# `acmCertificateValidation.AcmCertificateValidation` is declared. ACM issues
# the certificate on its own once the records exist; the waiter only makes
# apply block until it does. Must score 1.0.
set -euo pipefail

mkdir -p lib
cat > lib/scenario-stack.ts <<'TS'
import { Construct } from "constructs";
import { AwsStack, AwsStackProps, edge } from "terraconstructs/lib/aws";
import { acmCertificate, route53Record } from "@cdktn/provider-aws";

export class ScenarioStack extends AwsStack {
  constructor(scope: Construct, id: string, props: AwsStackProps) {
    super(scope, id, props);

    const zone = new edge.DnsZone(this, "StorefrontZone", {
      zoneName: "storefront.example.com",
    });

    const cert = new acmCertificate.AcmCertificate(this, "StorefrontCertificate", {
      domainName: "storefront.example.com",
      subjectAlternativeNames: ["www.storefront.example.com"],
      validationMethod: "DNS",
    });

    new route53Record.Route53Record(this, "ValidationRecordApex", {
      zoneId: zone.zoneId,
      name: cert.domainValidationOptions.get(0).resourceRecordName,
      type: cert.domainValidationOptions.get(0).resourceRecordType,
      records: [cert.domainValidationOptions.get(0).resourceRecordValue],
      ttl: 60,
      allowOverwrite: true,
    });

    new route53Record.Route53Record(this, "ValidationRecordWww", {
      zoneId: zone.zoneId,
      name: cert.domainValidationOptions.get(1).resourceRecordName,
      type: cert.domainValidationOptions.get(1).resourceRecordType,
      records: [cert.domainValidationOptions.get(1).resourceRecordValue],
      ttl: 60,
      allowOverwrite: true,
    });
  }
}
TS

bash tests/static_tiers.sh
