#!/usr/bin/env bash
# This fixture's own step 01 form -- HAND-AUTHORED. A trial making this mistake
# makes it at step 01, so the gates replay this instead of the step 01
# reference; graded 1.0 by step 01's oracle.
set -euo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
STEP=01 exec bash "$HERE/../../solve.sh" "$@"
