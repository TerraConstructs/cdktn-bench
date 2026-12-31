#!/usr/bin/env bash
# Step 01 reference -- HAND-AUTHORED. Writes the step 01 revision through the
# task-root reference (STEP=01), so the revision has one definition, and runs
# the staged step 01 static tiers.
set -euo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
STEP=01 exec bash "$HERE/../../../solution/solve.sh" "$@"
