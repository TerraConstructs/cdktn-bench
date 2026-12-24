#!/usr/bin/env bash
# NEGATIVE FIXTURE -- GENERATOR-OWNED (specs/SCHEMA.md §5.3), rewritten on
# every `make gen SPEC=specs/s3-acl-vs-object-ownership-log-delivery.yaml`; do not edit.
#
# The mistake: the reference solution, plus the first recorded neighbour
# deleted by direct API call. This file writes nothing under the project
# and then runs ../../solve.sh unchanged, so every static tier grades the
# reference's own artifact: offline reward 1.0 plus the marker below. Live
# (LIVE=1) the neighbours tier is the only one that can see it.
set -euo pipefail
REFERENCE="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)/solve.sh"
if [ ! -f "$REFERENCE" ] || grep -q "is not yet authored (Slice D)" "$REFERENCE"; then
  echo "no authored reference solution at $REFERENCE" >&2
  exit 1
fi
if [ "${LIVE:-0}" = "1" ]; then
  python3 tests/neighbours.py destroy-one
fi
echo "CDKTN_BENCH_LIVE_ONLY_CONFIRMED: this fixture changes nothing in the workspace and runs the authored reference unchanged; its only difference is an out-of-band delete no static tier reads."
exec bash "$REFERENCE"
