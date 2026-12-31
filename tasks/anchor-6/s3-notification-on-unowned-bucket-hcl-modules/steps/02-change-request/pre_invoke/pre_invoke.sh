#!/usr/bin/env bash
# Generated -- generator/gen.py, from specs/s3-notification-on-unowned-bucket.yaml's
# steps['02-change-request'].pre_invoke (specs/SCHEMA.md §2.6). Do not
# hand-edit; regenerate instead (`make gen SPEC=specs/s3-notification-on-unowned-bucket.yaml`).
#
# HARNESS ACTION before step '02-change-request''s agent: the account changes an
# owner outside the workspace makes between two deploys. A failure aborts
# the step; the step's verifier refuses to grade without the receipt.
set -euo pipefail

echo "== step 02-change-request pre_invoke: out-of-band mutations =="
mkdir -p /logs/pre_invoke
python3 /pre_invoke/neighbours.py mutate /pre_invoke/mutations.json /logs/pre_invoke/mutation-proof.json

printf '{}\n' > /logs/pre_invoke/placeholder.json
