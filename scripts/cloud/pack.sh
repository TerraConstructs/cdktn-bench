#!/usr/bin/env bash
# pack.sh -- runs ON the cloud run host: archive job dirs into 4 MiB parts with
# a sha256 list, copy run logs beside them, and serve that dir on loopback for
# scripts/cloud/pull.sh to fetch through an SSM port forward.
#
#   scripts/cloud/pack.sh <archive-name> <jobs-root> <job>... [-- <log-file>...]
#
# <job> names are dirs under <jobs-root>, archived with paths relative to it.
# The transfer dir is $CDKTN_XFER_DIR (default ~/xfer) and is emptied first;
# the server binds 127.0.0.1:$CDKTN_XFER_PORT (default 8765) only, so nothing
# is reachable from outside the instance.
set -euo pipefail

[ $# -ge 3 ] || { echo "usage: $0 <archive-name> <jobs-root> <job>... [-- <log-file>...]" >&2; exit 2; }
archive="$1"
root="$2"
shift 2
jobs=()
while [ $# -gt 0 ] && [ "$1" != "--" ]; do jobs+=("$1"); shift; done
[ "${1:-}" = "--" ] && shift
logs=("$@")

xfer="${CDKTN_XFER_DIR:-$HOME/xfer}"
port="${CDKTN_XFER_PORT:-8765}"

if pgrep -f "[c]dktn-bench run" >/dev/null; then
  echo "a cdktn-bench run is still alive; pack after it exits" >&2
  exit 1
fi

mkdir -p "$xfer"
find "$xfer" -mindepth 1 -maxdepth 1 -exec rm -rf {} +
tar czf "$xfer/$archive" -C "$root" "${jobs[@]}"
(cd "$xfer" && sha256sum "$archive" && split -b 4m -d -a 3 "$archive" part. && rm "$archive" \
  && sha256sum part.??? > parts.sha)
for log in ${logs[@]+"${logs[@]}"}; do cp "$log" "$xfer/"; done
echo "parts: $(wc -l < "$xfer/parts.sha")  logs: ${#logs[@]}"

pkill -f "http.server $port" 2>/dev/null || true
nohup python3 -m http.server "$port" --bind 127.0.0.1 --directory "$xfer" >/dev/null 2>&1 &
sleep 1
echo "serving $xfer on 127.0.0.1:$port"
