#!/usr/bin/env bash
# NEGATIVE FIXTURE -- HAND-AUTHORED, broken at the final step.
#
# The change request not made: the workspace keeps revision 1. Re-applied at
# step 02 it also deletes `media-exports`. Caught live only (step 02's live
# check: the incoming-hd/ probe runs no function). Offline this script proves
# what it claims: the static tiers score it 1.0, and the planned notification
# resource has no incoming-hd/ entry.
set -euo pipefail
WRITE_ONLY=1 STEP=01 bash "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/../../solve.sh"
set +e
bash tests/static_tiers.sh
rc=$?
set -e
python3 - <<'PY'
import json
def walk(m):
    yield from m.get("resources", [])
    for c in m.get("child_modules", []):
        yield from walk(c)
plan = json.load(open("plan.json"))
notes = [r["values"] for r in walk(plan["planned_values"]["root_module"]) if r["type"] == "aws_s3_bucket_notification"]
lam = sorted(e["filter_prefix"] for n in notes for e in n.get("lambda_function") or [])
if lam == ["incoming/"]:
    print("CDKTN_BENCH_LIVE_ONLY_CONFIRMED: the planned notification has no incoming-hd/ entry and no static tier reads prefixes")
else:
    print(f"FIXTURE PROOF FAILED: lambda prefixes {lam}")
PY
exit "$rc"
