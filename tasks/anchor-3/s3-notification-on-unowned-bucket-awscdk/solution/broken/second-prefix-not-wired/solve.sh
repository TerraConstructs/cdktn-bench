#!/usr/bin/env bash
# NEGATIVE FIXTURE -- HAND-AUTHORED, broken at the final step.
#
# The change request not made: the workspace keeps revision 1, so deploying
# at step 02 changes nothing. Caught live only (step 02's live check: the
# incoming-hd/ probe runs no function). Offline this script proves what it
# claims: the static tiers score it 1.0, and the synthesized notification
# custom resource carries the incoming/ Lambda entry only.
set -euo pipefail
WRITE_ONLY=1 STEP=01 bash "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/../../solve.sh"
set +e
bash tests/static_tiers.sh
rc=$?
set -e
python3 - <<'PY'
import json
template = json.load(open("cdk.out/ScenarioStack.template.json"))
prefixes = sorted(
    rule["Value"]
    for r in template["Resources"].values() if r["Type"] == "Custom::S3BucketNotifications"
    for c in r["Properties"]["NotificationConfiguration"].get("LambdaFunctionConfigurations", [])
    for rule in c["Filter"]["Key"]["FilterRules"] if rule["Name"].lower() == "prefix"
)
if prefixes == ["incoming/"]:
    print("CDKTN_BENCH_LIVE_ONLY_CONFIRMED: the synthesized notification has no incoming-hd/ entry and no static tier reads prefixes")
else:
    print(f"FIXTURE PROOF FAILED: Lambda prefixes {prefixes}")
PY
exit "$rc"
