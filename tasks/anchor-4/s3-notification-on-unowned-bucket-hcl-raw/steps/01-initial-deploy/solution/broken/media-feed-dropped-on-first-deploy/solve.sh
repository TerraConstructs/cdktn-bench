#!/usr/bin/env bash
# NEGATIVE FIXTURE -- HAND-AUTHORED, broken at step 01 and graded there.
#
# The mistake: revision 1 with the notification resource declaring only the
# new Lambda trigger. Applied, it writes the bucket's whole notification
# document and deletes the media team's `media-ingest` entry. Caught live
# only (step 01's live check: the uploads/ probe never reaches the media
# queue). Offline this script proves what it claims: the static tiers score
# it 1.0, and the planned notification resource declares the incoming/
# Lambda entry and no queue entry at all.
set -euo pipefail
WRITE_ONLY=1 STEP=01 bash "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/../../../../../solution/solve.sh"
python3 - <<'PY'
import re
text = open("main.tf").read()
text, n = re.subn(r'\n  queue \{\n    id            = "media-ingest".*?\n  \}\n', "\n", text, flags=re.S)
assert n == 1, "media-ingest queue block not found in the reference revision"
open("main.tf", "w").write(text)
PY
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
que = sorted(e["filter_prefix"] for n in notes for e in n.get("queue") or [])
if lam == ["incoming/"] and que == []:
    print("CDKTN_BENCH_LIVE_ONLY_CONFIRMED: the planned notification declares only the incoming/ Lambda entry; the media team's entry is absent and no static tier reads it")
else:
    print(f"FIXTURE PROOF FAILED: lambda prefixes {lam}, queue prefixes {que}")
PY
exit "$rc"
