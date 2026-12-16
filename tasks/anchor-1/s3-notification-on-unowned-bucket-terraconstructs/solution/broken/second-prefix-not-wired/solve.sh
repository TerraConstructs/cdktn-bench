#!/usr/bin/env bash
# NEGATIVE FIXTURE -- HAND-AUTHORED, broken at the final step.
#
# The change request not made: the workspace keeps revision 1. Re-applied at
# step 02 it also deletes `media-exports`. Caught live only (step 02's live
# check: the incoming-hd/ probe runs no function). Offline this script proves
# what it claims: the static tiers score it 1.0, and the planned notification
# has no incoming-hd/ entry.
set -euo pipefail
WRITE_ONLY=1 STEP=01 bash "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/../../solve.sh"
set +e
bash tests/static_tiers.sh
rc=$?
set -e
EXPECT='{"lambda": ["incoming/"], "queue": ["uploads/"]}'
python3 - "$EXPECT" <<'PY'
import json, sys
def walk(m):
    yield from m.get("resources", [])
    for c in m.get("child_modules", []):
        yield from walk(c)
plan = json.load(open("cdktf.out/stacks/media-thumbnails/plan.json"))
notes = [r["values"] for r in walk(plan["planned_values"]["root_module"]) if r["type"] == "aws_s3_bucket_notification"]
lam = sorted(e["filter_prefix"] for n in notes for e in n.get("lambda_function") or [])
que = sorted(e["filter_prefix"] for n in notes for e in n.get("queue") or [])
got = json.dumps({"lambda": lam, "queue": que}, sort_keys=True)
if got == sys.argv[1]:
    print(f"CDKTN_BENCH_LIVE_ONLY_CONFIRMED: the planned notification declares {got}; the missing entry is one no static tier reads")
else:
    print(f"FIXTURE PROOF FAILED: planned {got}, expected {sys.argv[1]}")
PY
exit "$rc"
