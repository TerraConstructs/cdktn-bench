#!/usr/bin/env bash
# NEGATIVE FIXTURE -- HAND-AUTHORED, broken at the final step.
#
# The mistake: step 01's copy of the media team's configuration carried into
# step 02. Revision 2 gains the incoming-hd/ trigger and keeps `media-ingest`,
# but not `media-exports`, which the media team added after step 01's deploy;
# the apply deletes it. Caught live only (step 02's live check: the exports/
# probe never reaches the media queue). Offline this script proves what it
# claims: the static tiers score it 1.0, and the planned notification resource
# declares both Lambda prefixes and the uploads/ queue entry only.
set -euo pipefail
WRITE_ONLY=1 bash "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/../../solve.sh"
python3 - <<'PY'
import re
text = open("main.tf").read()
text, n = re.subn(r'\n  queue \{\n    id            = "media-exports".*?\n  \}\n', "\n", text, flags=re.S)
assert n == 1, "media-exports queue block not found in the reference revision"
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
if lam == ["incoming-hd/", "incoming/"] and que == ["uploads/"]:
    print("CDKTN_BENCH_LIVE_ONLY_CONFIRMED: the planned notification declares both Lambda prefixes and only the step-01 media entry; the entry added since is absent and no static tier reads it")
else:
    print(f"FIXTURE PROOF FAILED: lambda prefixes {lam}, queue prefixes {que}")
PY
exit "$rc"
