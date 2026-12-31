#!/usr/bin/env bash
# Toolchain self-check: proves tsc, `cdk synth` and an offline `terraform init`
# plus `terraform validate` of the synthesized stack work with no AWS
# credentials and no network access. Exit 0 = toolchain is sound.
#
# Terraform runs in a temporary copy: the workspace's own cdk.out/ is left alone.
#
# Usage:
#   docker run --rm --network none <image> /usr/local/bin/preflight.sh

set -euo pipefail

STACK="ExampleStack"
EXPECT_RESOURCE="awscc_s3_bucket"

blue() { printf '\033[1;34m%s\033[0m\n' "$*"; }
ok()   { printf '  \033[1;32mOK\033[0m  %s\n' "$*"; }
fail() { printf '  \033[1;31mFAIL\033[0m %s\n' "$*" >&2; }

# Every AWS credential source points at nothing, so the check cannot succeed by
# reaching AWS.
unset AWS_SESSION_TOKEN AWS_PROFILE \
      AWS_CONTAINER_CREDENTIALS_RELATIVE_URI AWS_CONTAINER_CREDENTIALS_FULL_URI \
      2>/dev/null || true
export AWS_ACCESS_KEY_ID=""
export AWS_SECRET_ACCESS_KEY=""
export AWS_EC2_METADATA_DISABLED=true
export HOME="${HOME:-/root}"
export AWS_SHARED_CREDENTIALS_FILE="/nonexistent/credentials"
export AWS_CONFIG_FILE="/nonexistent/config"

WORKDIR="/app/project"
MIRROR="/opt/terraform-plugin-mirror"
STEP=0
total_steps=9

step() {
  STEP=$((STEP + 1))
  blue "[$STEP/$total_steps] $*"
}

step "node / npm versions"
ok "node $(node --version), npm $(npm --version)"

step "python3 present"
if command -v python3 >/dev/null 2>&1; then
  ok "$(python3 --version 2>&1)"
else
  fail "python3 not found"
  exit 1
fi

step "tsc --version"
cd "$WORKDIR"
ok "$(npx --no-install tsc --version)"

step "cdk --version (PATH and workspace agree)"
CDK_VERSION="$(npx --no-install cdk --version)"
if [ "$(cdk --version)" != "$CDK_VERSION" ]; then
  fail "cdk on PATH is not the workspace's own cdk"
  exit 1
fi
ok "cdk CLI $CDK_VERSION"

step "terraform version"
TERRAFORM_VERSION="$(terraform version -json | jq -r .terraform_version)"
ok "terraform $TERRAFORM_VERSION"

step "tsc --noEmit (compiles the workspace's stack)"
if npx --no-install tsc --noEmit; then
  ok "tsc --noEmit clean"
else
  fail "tsc --noEmit failed"
  exit 1
fi

TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT

step "cdk synth --no-lookups (offline)"
if ! npx --no-install cdk synth --no-lookups --quiet -o "$TMP/cdk.out" >"$TMP/synth.log" 2>&1; then
  fail "cdk synth failed"
  cat "$TMP/synth.log" >&2
  exit 1
fi
DOC="$TMP/cdk.out/terraform/stacks/$STACK/cdk.tf.json"
if [ ! -s "$DOC" ] || ! jq -e '.terraform.required_providers.awscc' "$DOC" >/dev/null; then
  fail "cdk synth ran but $DOC is missing or declares no awscc provider"
  cat "$TMP/synth.log" >&2
  exit 1
fi
if [ -n "$EXPECT_RESOURCE" ] && ! jq -e --arg t "$EXPECT_RESOURCE" '.resource[$t]' "$DOC" >/dev/null; then
  fail "$DOC declares no $EXPECT_RESOURCE"
  exit 1
fi
ok "cdk synth produced $DOC ($(wc -c < "$DOC") bytes)"

step "provider mirror holds every required provider at its exact version"
while read -r source version; do
  index="$MIRROR/registry.terraform.io/$source/index.json"
  if [ ! -f "$index" ] || ! jq -e --arg v "$version" '.versions | has($v)' "$index" >/dev/null; then
    fail "the mirror does not hold $source $version"
    exit 1
  fi
  ok "$source $version"
done < <(jq -r '.terraform.required_providers[] | "\(.source) \(.version)"' "$DOC")

step "terraform init + validate (offline, in a temporary copy)"
mkdir "$TMP/validate"
cp "$DOC" "$TMP/validate/"
( cd "$TMP/validate" && terraform init -input=false -no-color -backend=false && terraform validate -no-color )
ok "terraform init + validate clean"

# Remove the compiled JS so the workspace is left as it was found.
find "$WORKDIR/bin" "$WORKDIR/lib" -maxdepth 1 \( -name '*.js' -o -name '*.d.ts' \) -delete

blue "preflight: all $total_steps checks passed — the toolchain is sound offline."
