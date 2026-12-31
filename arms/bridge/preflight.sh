#!/usr/bin/env bash
# cdktn-bench / arms/bridge / preflight.sh
#
# Host-side entry point: builds the bridge arm image (if not already built) and
# runs its in-container preflight check with no network and no AWS credentials.
#
# The image installs six vendored tarballs. scripts/bridge_tarballs.py checks
# they are present and match arms/bridge/tarballs.manifest.json first.
#
# Usage:
#   ./preflight.sh                  # build (if needed) + run
#   IMAGE_TAG=my/tag ./preflight.sh # override the image tag

set -euo pipefail

ARM_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
IMAGE_TAG="${IMAGE_TAG:-cdktn-bench/bridge:dev}"

if [ "${SKIP_BUILD:-}" != "1" ]; then
  python3 "${ARM_DIR}/../../scripts/bridge_tarballs.py" verify
  echo "==> docker build -t ${IMAGE_TAG} -f environment/Dockerfile environment/"
  docker build -t "${IMAGE_TAG}" -f "${ARM_DIR}/environment/Dockerfile" "${ARM_DIR}/environment"
fi

echo "==> docker run --rm --network none --memory 4g ${IMAGE_TAG} /usr/local/bin/preflight.sh"
docker run --rm --network none --memory 4g --entrypoint /usr/local/bin/preflight.sh "${IMAGE_TAG}"
