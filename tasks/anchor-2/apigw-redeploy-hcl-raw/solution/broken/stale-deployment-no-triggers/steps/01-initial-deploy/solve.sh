#!/usr/bin/env bash
# Step-01 form of ../../solve.sh: revision 1 with no `triggers` on the
# deployment, a correct day-1 deployment that must score 1.0 at step 01.
set -euo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
STEP=01 exec bash "$HERE/../../solve.sh" "$@"
