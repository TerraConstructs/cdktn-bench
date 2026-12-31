#!/usr/bin/env bash
# Step-01 form of ../../solve.sh: revision 1 with the same deployment, which
# step 01 accepts (it asks for no redeploy) and must score 1.0.
set -euo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
STEP=01 exec bash "$HERE/../../solve.sh" "$@"
