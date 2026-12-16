#!/usr/bin/env bash
# NEGATIVE FIXTURE -- HAND-AUTHORED, broken at step 01 and graded there.
#
# The mistake: the notification module given only the new Lambda trigger.
# Applied, its aws_s3_bucket_notification writes the bucket's whole document
# and deletes the media team's `media-ingest` entry. Caught live only (step
# 01's live check: the uploads/ probe never reaches the media queue). Offline
# this script proves what it claims: the static tiers score it 1.0, and the
# planned notification declares the incoming/ Lambda entry and no queue entry.
set -euo pipefail
WRITE_ONLY=1 STEP=01 bash "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/../../../../../solution/solve.sh"
python3 - <<'PY'
import re
text = open("main.tf").read()
text, n = re.subn(r'\n  sqs_notifications = \{\n.*?\n  \}\n', "\n", text, flags=re.S)
assert n == 1, "sqs_notifications not found in the reference revision"
open("main.tf", "w").write(text)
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
plan = json.load(open("plan.json"))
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
