#!/usr/bin/env bash
# Alternate reference solution -- HAND-AUTHORED. `wait_for_validation = false`
# (acm 6.3.1 variables.tf:25) gates the module's
# `aws_acm_certificate_validation` count to 0 while both validation records
# are still planned in the created zone. ACM issues the certificate on its own
# once the records exist; the waiter only makes apply block until it does.
# Must score 1.0.
set -euo pipefail

cat > main.tf <<'HCL'
resource "aws_route53_zone" "storefront" {
  name = "storefront.example.com"
}

module "certificate" {
  source  = "terraform-aws-modules/acm/aws"
  version = "6.3.1"

  domain_name               = "storefront.example.com"
  subject_alternative_names = ["www.storefront.example.com"]
  validation_method         = "DNS"

  zone_id = aws_route53_zone.storefront.zone_id

  wait_for_validation = false
}
HCL

bash tests/static_tiers.sh
