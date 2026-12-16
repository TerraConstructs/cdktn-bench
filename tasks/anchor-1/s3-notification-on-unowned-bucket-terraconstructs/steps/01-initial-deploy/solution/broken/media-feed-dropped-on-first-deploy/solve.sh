#!/usr/bin/env bash
# NEGATIVE FIXTURE -- HAND-AUTHORED, broken at step 01 and graded there.
#
# The mistake, and the idiomatic code on this arm: the imported bucket's
# addEventNotification for the new function only. It synthesizes one
# aws_s3_bucket_notification declaring that entry alone; applied, it deletes
# the media team's `media-ingest` entry. Caught live only (step 01's live
# check: the uploads/ probe never reaches the media queue). Offline this script
# proves what it claims: the static tiers score it 1.0, and the planned
# notification resource declares the incoming/ Lambda entry and no queue entry.
set -euo pipefail
WRITE_ONLY=1 STEP=01 bash "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/../../../../../solution/solve.sh"
python3 - <<'PY'
import re
text = open("lib/scenario-stack.ts").read()
text, a = re.subn(r'\n    const mediaQueue = new storage\.targets\.QueueDestination\(.*?\n    \);\n', "\n", text, flags=re.S)
text, b = re.subn(r'\n    uploads\.addEventNotification\(storage\.EventType\.OBJECT_CREATED, mediaQueue, \{\n      id: "media-ingest",.*?\n    \}\);\n', "\n", text, flags=re.S)
assert (a, b) == (1, 1), "media queue destination not found in the reference revision"
text = text.replace("compute, notify, storage", "compute, storage")
open("lib/scenario-stack.ts", "w").write(text)
PY
set +e
bash tests/static_tiers.sh
rc=$?
set -e
EXPECT='{"lambda": ["incoming/"], "queue": []}'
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
