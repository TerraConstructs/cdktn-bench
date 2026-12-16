#!/usr/bin/env bash
# Toolchain self-check: the terraform CLI and the local hashicorp/aws provider
# mirror are enough to `init` and `validate` a minimal aws_s3_bucket
# configuration with no network access. `terraform plan` is attempted too
# (best-effort, dummy static credentials) but is not required to pass: plan
# needs a configured provider client, validate only the provider schema.
#
# Exit code 0 iff terraform version + init + validate all succeed.
set -euo pipefail

FIXTURES_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/fixtures" && pwd)"

echo "###############################################"
echo "# terraform toolchain preflight"
echo "###############################################"

echo
echo "== terraform version =="
terraform version

echo
echo "== jq version =="
jq --version

echo
echo "== provider filesystem mirror contents =="
find /opt/terraform-plugin-mirror -type f | sort

cd "$FIXTURES_DIR"
# Fresh working state every run so this script gives the same result when re-run
# inside a persistent container.
rm -rf .terraform .terraform.lock.hcl

echo
echo "== terraform init (offline: filesystem_mirror only, no direct{} fallback) =="
terraform init -input=false

echo
echo "== terraform validate (offline) =="
terraform validate

echo
echo "== [informational, non-gating] terraform plan (dummy credentials + skip_* flags) =="
if terraform plan -input=false -out=/tmp/hcl-raw-preflight.tfplan 2>&1; then
  echo
  echo "plan: succeeded offline for this fixture (new resource, no data sources, no refresh)."
else
  plan_status=$?
  echo
  echo "plan: did not succeed offline (exit ${plan_status}); plan needs a" \
       "configured provider client, which can require reaching AWS endpoints." >&2
fi

echo
echo "###############################################"
echo "# PREFLIGHT PASS: terraform version + offline init + offline validate all green"
echo "###############################################"
