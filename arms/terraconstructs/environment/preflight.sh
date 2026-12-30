#!/usr/bin/env bash
# Toolchain self-check.
#
# 1. Prints every toolchain version.
# 2. Synthesizes the app in /app/project (main.ts) with `cdktn synth`, with no
#    terraform invocation, no AWS credentials and no network (provider
#    bindings are prebuilt npm packages).
# 3. Checks the synthesized output is valid Terraform JSON containing the
#    expected resource types, so a no-op synth cannot pass.
# 4. Checks the local provider mirror holds, for every provider binding
#    terraconstructs peer-depends on, the exact version that binding emits.
#    kreuzwerker/docker is the one exclusion (see mirror-src/main.tf).
# 5. Runs `terraform init` + `terraform validate` on the synthesized
#    cdk.tf.json from the local provider mirror (see
#    /etc/terraform.d/cli.tfrc). `terraform plan` needs AWS credentials and is
#    not run here.
set -euo pipefail

echo "=== python3 present ==="
if command -v python3 >/dev/null 2>&1; then
  echo "OK: python3 $(python3 --version 2>&1)"
else
  echo "FAIL: python3 not found"
  exit 1
fi
echo

echo "=== versions ==="
echo "node:            $(node --version)"
echo "npm:             $(npm --version)"
echo "typescript:      $(npx --no-install tsc --version)"
echo "cdktn (cli):     $(npx --no-install cdktn --version)"
echo "terraform:       $(terraform version -json | node -e 'let d="";process.stdin.on("data",c=>d+=c);process.stdin.on("end",()=>console.log(JSON.parse(d).terraform_version))')"
echo "terraconstructs: $(node -e "console.log(require('terraconstructs/package.json').version)")"
echo

echo "=== cdktn synth (offline) ==="
cd /app/project
rm -rf cdktf.out
npx --no-install cdktn synth
echo

OUT_FILE="cdktf.out/stacks/preflight/cdk.tf.json"
if [ ! -f "$OUT_FILE" ]; then
  echo "FAIL: expected synth output not found at $OUT_FILE"
  find cdktf.out -maxdepth 3 -type f || true
  exit 1
fi

echo "=== validating synthesized Terraform JSON ==="
node <<'NODE'
const fs = require("fs");
const path = "cdktf.out/stacks/preflight/cdk.tf.json";
const doc = JSON.parse(fs.readFileSync(path, "utf8"));

const resourceTypes = Object.keys(doc.resource || {});
console.log("resource types found:", resourceTypes.join(", ") || "(none)");

const required = ["aws_s3_bucket", "aws_cloudwatch_log_group"];
const missing = required.filter((t) => !resourceTypes.includes(t));
if (missing.length > 0) {
  console.error("FAIL: missing expected resource types:", missing.join(", "));
  process.exit(1);
}

const logGroup = Object.values(doc.resource.aws_cloudwatch_log_group)[0];
if (logGroup.retention_in_days !== 14) {
  console.error(
    "FAIL: expected retention_in_days=14 (RetentionDays.TWO_WEEKS), got",
    logGroup.retention_in_days,
  );
  process.exit(1);
}

console.log("OK: aws_s3_bucket + aws_cloudwatch_log_group present, retention_in_days=14");
NODE

echo
echo "=== provider filesystem mirror contents ==="
find /opt/terraform-plugin-mirror -type f | sort

echo
echo "=== provider filesystem mirror covers every installed binding but the excluded one ==="
node <<'NODE'
const fs = require("fs");
// Image assets need a Docker daemon, which this container does not have.
const NOT_MIRRORED = ["kreuzwerker/docker"];
const manifest = (name) =>
  JSON.parse(fs.readFileSync(`node_modules/${name}/package.json`, "utf8"));

const bindings = Object.keys(manifest("terraconstructs").peerDependencies || {})
  .filter((name) => name.startsWith("@cdktn/provider-"));
if (bindings.length === 0) {
  console.error("FAIL: terraconstructs declares no @cdktn/provider-* peer dependency");
  process.exit(1);
}

let missing = 0;
for (const binding of bindings) {
  const { name, version } = manifest(binding).cdktn.provider;
  if (NOT_MIRRORED.some((source) => name.endsWith(`/${source}`))) {
    console.log(`SKIP: ${binding} emits ${name} ${version}, excluded from the mirror`);
    continue;
  }
  const index = `/opt/terraform-plugin-mirror/${name}/index.json`;
  const mirrored = fs.existsSync(index)
    ? Object.keys(JSON.parse(fs.readFileSync(index, "utf8")).versions)
    : [];
  const ok = mirrored.includes(version);
  if (!ok) missing += 1;
  console.log(
    `${ok ? "OK" : "FAIL"}: ${binding} emits ${name} ${version}` +
      (ok ? "" : `, mirror has: ${mirrored.join(", ") || "nothing"}`),
  );
}
process.exit(missing === 0 ? 0 : 1);
NODE

STACK_DIR="cdktf.out/stacks/preflight"
echo
echo "=== terraform init (offline: filesystem_mirror only, no direct{} fallback) ==="
( cd "$STACK_DIR" && rm -rf .terraform .terraform.lock.hcl && terraform init -input=false )

echo
echo "=== terraform validate (offline) ==="
( cd "$STACK_DIR" && terraform validate )

echo
echo "=== preflight PASSED ==="
