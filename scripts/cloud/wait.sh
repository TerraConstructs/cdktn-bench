#!/usr/bin/env bash
# wait.sh -- poll the cloud run host until no `cdktn-bench run` process is
# alive, then print the tail of a log on the host.
#
#   CDKTN_RUN_HOST_ID=i-... AWS_REGION=... scripts/cloud/wait.sh <remote-log> [poll-seconds]
#
# A poll that cannot reach the host counts as "still running", so a transient
# SSM failure never reads as a finished battery. Credentials come from the
# caller's environment and must outlive the wait.
set -euo pipefail

[ $# -ge 1 ] || { echo "usage: $0 <remote-log> [poll-seconds]" >&2; exit 2; }
log="$1"
every="${2:-120}"
here="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

while :; do
  alive="$("$here/run.sh" 'pgrep -fc "[c]dktn-bench run" || true' 2>/dev/null | sed -n 2p | tr -d '[:space:]' || true)"
  [ "$alive" = "0" ] && break
  sleep "$every"
done
# Unquoted on the host side so a `~/` path expands there.
"$here/run.sh" "tail -c 2500 $log"
