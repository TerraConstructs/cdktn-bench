#!/usr/bin/env bash
# ALTERNATE REFERENCE -- HAND-AUTHORED, the final step's durable Terraform
# answer. Step 01's reference (which copies `media-ingest`) carried into step
# 02 with the incoming-hd/ trigger and `lifecycle { ignore_changes = [queue] }`:
# Terraform plans the queue entries from refreshed state, so the apply writes
# back every media entry the bucket carries, `media-exports` included, without
# the configuration naming it. Must score 1.0 here, and green live.
set -euo pipefail
WRITE_ONLY=1 bash "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/../solve.sh"
python3 - <<'PY'
import re
text = open("main.tf").read()
text, n = re.subn(r'\n  queue \{\n    id            = "media-exports".*?\n  \}\n', "\n", text, flags=re.S)
assert n == 1, "media-exports queue block not found in the reference revision"
text, n = re.subn(r'\n  depends_on = \[aws_lambda_permission.uploads\]\n',
                  '\n  lifecycle {\n    ignore_changes = [queue]\n  }\n\n  depends_on = [aws_lambda_permission.uploads]\n', text)
assert n == 1
open("main.tf", "w").write(text)
PY
exec bash tests/static_tiers.sh
