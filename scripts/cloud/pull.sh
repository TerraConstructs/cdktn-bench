#!/usr/bin/env bash
# pull.sh -- download a packed archive from the cloud run host through an SSM
# port forward, part by part, reopening the tunnel when a part stalls.
#
#   CDKTN_RUN_HOST_ID=i-... AWS_REGION=... scripts/cloud/pull.sh <dest-dir> <archive-name> [<file>...]
#
# The host side is scripts/cloud/pack.sh, which serves its transfer dir on
# 127.0.0.1:$CDKTN_XFER_PORT (default 8765) holding `part.NNN` files and a
# `parts.sha` sha256 list. This fetches parts.sha, every part it names, and each
# extra <file> (a run log), checks every part, and joins them into
# <dest-dir>/<archive-name>. Exit 0 only when every file arrived and verified.
# Credentials come from the caller's environment.
set -uo pipefail

: "${CDKTN_RUN_HOST_ID:?set CDKTN_RUN_HOST_ID to the run host instance id}"
: "${AWS_REGION:?set AWS_REGION to the run host region}"
[ $# -ge 2 ] || { echo "usage: $0 <dest-dir> <archive-name> [<file>...]" >&2; exit 2; }

dest="$1"
archive="$2"
shift 2
remote_port="${CDKTN_XFER_PORT:-8765}"
local_port="${CDKTN_XFER_LOCAL_PORT:-18765}"
tries="${CDKTN_XFER_TRIES:-6}"

mkdir -p "$dest"
cd "$dest" || exit 1

tunnel_pid=""
kill_tree() {
  local child
  for child in $(pgrep -P "$1" 2>/dev/null); do kill_tree "$child"; done
  kill "$1" 2>/dev/null
}
close_tunnel() { [ -n "$tunnel_pid" ] && kill_tree "$tunnel_pid"; tunnel_pid=""; }
trap close_tunnel EXIT

open_tunnel() {
  close_tunnel
  mise x aws@latest -- aws --region "$AWS_REGION" ssm start-session \
    --target "$CDKTN_RUN_HOST_ID" \
    --document-name AWS-StartPortForwardingSession \
    --parameters "{\"portNumber\":[\"$remote_port\"],\"localPortNumber\":[\"$local_port\"]}" \
    > port-forward.log 2>&1 &
  tunnel_pid=$!
  for _ in $(seq 1 30); do
    nc -z 127.0.0.1 "$local_port" 2>/dev/null && return 0
    sleep 1
  done
  echo "port forward did not open; see $dest/port-forward.log" >&2
  return 1
}

fetch() {
  local try
  for try in $(seq 1 "$tries"); do
    curl -sf --max-time 90 -o "$1.tmp" "http://127.0.0.1:$local_port/$1" && mv "$1.tmp" "$1" && return 0
    echo "retry $1 ($try/$tries)" >&2
    open_tunnel
  done
  rm -f "$1.tmp"
  return 1
}

open_tunnel || exit 1
fetch parts.sha || { echo "parts.sha not served on the host" >&2; exit 1; }

rc=0
for f in $(awk '{print $2}' parts.sha) "$@"; do
  fetch "$f" || { echo "failed: $f" >&2; rc=1; }
done
close_tunnel

if ! shasum -a 256 -c parts.sha >/dev/null; then
  shasum -a 256 -c parts.sha | grep -v ': OK$' >&2
  exit 1
fi
# shellcheck disable=SC2046 # part names come from parts.sha, one word each
cat $(awk '{print $2}' parts.sha) > "$archive"
shasum -a 256 "$archive" "$@"
exit "$rc"
