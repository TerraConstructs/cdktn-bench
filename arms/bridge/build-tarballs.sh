#!/usr/bin/env bash
# Rebuilds the bridge arm's six tarballs from the repositories and commits in
# tarballs.manifest.json. For a Linux build host with node 22, pnpm, yarn, git,
# jq, about 20 GB of disk and network access; not for a laptop.
#
# A rebuild never has the recorded archive bytes, so it ends with a comparison
# by packed content. Equal content still needs `bridge_tarballs.py adopt`,
# because package-lock.json pins the archive bytes.
#
# Usage: arms/bridge/build-tarballs.sh <work-dir> <output-dir>
set -euo pipefail

[ $# -eq 2 ] || { sed -n '2,11p' "$0" >&2; exit 2; }
ARM_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$ARM_DIR/../.." && pwd)"
MANIFEST="$ARM_DIR/tarballs.manifest.json"
mkdir -p "$1" "$2"
WORK="$(cd "$1" && pwd)"
OUT="$(cd "$2" && pwd)"

field() { jq -er --arg f "$1" ".tarballs[] | select(.file == \$f) | $2" "$MANIFEST"; }

# checkout <tarball> <dir>: the recorded commit, plus the recorded patch if any.
checkout() {
  local dir="$WORK/$2" patch
  if [ ! -d "$dir/.git" ]; then
    git clone --filter=blob:none --no-checkout "$(field "$1" .source.repo)" "$dir"
  fi
  git -C "$dir" checkout --force --detach "$(field "$1" .source.commit)"
  if patch="$(field "$1" .source.patch 2>/dev/null)"; then
    echo "$(field "$1" .source.patch_sha256)  $ARM_DIR/$patch" | sha256sum -c -
    git -C "$dir" apply "$ARM_DIR/$patch"
  fi
}

checkout cdktn-awscdk-backend.tgz backend
checkout aws-cdk-lib.tgz aws-cdk
checkout cdktn.tgz cdk-terrain
checkout cdktn-awscc.tgz cdktn-awscc
checkout aws-cdk-cli.tgz aws-cdk-cli

# The backend resolves the other three from its own local-packages/.
( cd "$WORK/aws-cdk" && yarn install --frozen-lockfile && npx lerna run build --scope=aws-cdk-lib --include-dependencies )
( cd "$WORK/cdk-terrain" && pnpm install --frozen-lockfile && pnpm build && pnpm package:js )
( cd "$WORK/cdktn-awscc" && pnpm install --frozen-lockfile && pnpm package --targets js )
CDKTN_TARBALL="$(ls "$WORK"/cdk-terrain/packages/cdktn/dist/js/cdktn@*.jsii.tgz)" \
AWS_CDK_FORK="$WORK/aws-cdk" CDKTN_AWSCC="$WORK/cdktn-awscc" \
  bash "$WORK/backend/scripts/local-deps.sh"
cp "$WORK"/backend/local-packages/{aws-cdk-lib,cdktn,cdktn-awscc}.tgz "$OUT/"

( cd "$WORK/backend" && pnpm install && cd bridge && pnpm build && pnpm pack --out "$OUT/cdktn-awscdk-backend.tgz" )
( cd "$WORK/backend/engine" && pnpm pack --out "$OUT/cdktn-awscdk-engine.tgz" )

# The CLI fork documents no pack command; this one is its workspace default.
( cd "$WORK/aws-cdk-cli" && yarn install --immutable && yarn workspace aws-cdk run build \
  && yarn workspace aws-cdk pack --out "$OUT/aws-cdk-cli.tgz" )

python3 "$REPO_ROOT/scripts/bridge_tarballs.py" compare --from "$OUT"
