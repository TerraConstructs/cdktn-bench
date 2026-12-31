#!/usr/bin/env bash
# Step 01's reference -- HAND-AUTHORED. Revision 1 of the whole-scenario
# reference, which owns the only definition of both revisions.
set -euo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
STEP=01 exec bash "$HERE/../../../solution/solve.sh" "$@"
