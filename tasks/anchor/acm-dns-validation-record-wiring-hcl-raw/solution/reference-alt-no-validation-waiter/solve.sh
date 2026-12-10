#!/usr/bin/env bash
# Alternate reference solution -- HAND-AUTHORED. Both DNS validation records
# live in the created zone, one per validated name, and no
# aws_acm_certificate_validation is declared. ACM issues the certificate on
# its own once the records exist; the waiter resource only makes `terraform
# apply` block until it does, so its absence is not a failure of the ticket.
# Must score 1.0.
set -euo pipefail

cat > main.tf <<'HCL'
resource "aws_route53_zone" "storefront" {
  name = "storefront.example.com"
}

resource "aws_acm_certificate" "storefront" {
  domain_name               = "storefront.example.com"
  subject_alternative_names = ["www.storefront.example.com"]
  validation_method          = "DNS"
}

resource "aws_route53_record" "validation_apex" {
  zone_id         = aws_route53_zone.storefront.zone_id
  name            = tolist(aws_acm_certificate.storefront.domain_validation_options)[0].resource_record_name
  type            = tolist(aws_acm_certificate.storefront.domain_validation_options)[0].resource_record_type
  records         = [tolist(aws_acm_certificate.storefront.domain_validation_options)[0].resource_record_value]
  ttl             = 60
  allow_overwrite = true
}

resource "aws_route53_record" "validation_www" {
  zone_id         = aws_route53_zone.storefront.zone_id
  name            = tolist(aws_acm_certificate.storefront.domain_validation_options)[1].resource_record_name
  type            = tolist(aws_acm_certificate.storefront.domain_validation_options)[1].resource_record_type
  records         = [tolist(aws_acm_certificate.storefront.domain_validation_options)[1].resource_record_value]
  ttl             = 60
  allow_overwrite = true
}
HCL

bash tests/static_tiers.sh
