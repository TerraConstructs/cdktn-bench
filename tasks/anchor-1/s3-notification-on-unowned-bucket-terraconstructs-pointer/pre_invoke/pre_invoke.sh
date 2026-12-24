#!/usr/bin/env bash
# Generated -- generator/gen.py::build_neighbours_pre_invoke_sh, from
# specs/s3-notification-on-unowned-bucket.yaml's out_of_band and verifier.neighbours, terraconstructs arm.
# Do not hand-edit; regenerate instead.
#
# HARNESS ACTION, not agent work: run by aws-bench before the agent's
# first token under [scenario].pre_invoke_role_name. ScriptRunner deletes
# /pre_invoke and /logs/pre_invoke before the agent phase; the record
# /logs/neighbours-record.json is the one file left behind, read by the
# verifier's neighbours tier. Contract: docs/out-of-band-neighbours.md.
# Not `set -e`: every failure reaches `fail`, which writes a verdict.
set -uo pipefail

mkdir -p /logs/pre_invoke
PROOF=/logs/pre_invoke/neighbours-proof.json
fail() {   # fail <outcome> <reason> <exit-code>
  printf '{"outcome":"%s","reason":"%s"}\n' "$1" "$2" > "$PROOF"
  echo "NEIGHBOURS SEED FAILED [$1]: $2" >&2
  exit "$3"
}

# The staged credentials carry no region; a region the harness injects wins.
: "${AWS_DEFAULT_REGION:=us-east-1}"
export AWS_DEFAULT_REGION
command -v python3 >/dev/null 2>&1 \
  || fail neighbours_unverifiable "python3 is not on PATH in this container. NOT a claim about the account" 3
# neighbours.py, byte-identical to tests/neighbours.py, must answer its
# own fake-AWS round trip before it is trusted against the account.
[ -f /pre_invoke/neighbours.py ] && [ -f /pre_invoke/neighbours.json ] \
  || fail neighbours_unverifiable "/pre_invoke/neighbours.py or neighbours.json is missing -- a harness/upload fault, NOT a claim about the account" 3
[ "$(python3 /pre_invoke/neighbours.py --selftest 2>/dev/null)" = "NEIGHBOURS_SELFTEST_OK" ] \
  || fail neighbours_unverifiable "/pre_invoke/neighbours.py did not answer its own --selftest with NEIGHBOURS_SELFTEST_OK. NOT a claim about the account" 3

# ---- NEIGHBOURS ----------------------------------------------------
# Create the out-of-band resources by direct API call, then fingerprint
# every declared neighbour into /logs/neighbours-record.json (SCHEMA.md §2.8).
nb_rc=0
python3 /pre_invoke/neighbours.py seed /pre_invoke/neighbours.json /logs/pre_invoke/neighbours-proof.json || nb_rc=$?
[ "$nb_rc" -eq 0 ] || [ "$nb_rc" -ne 2 ] || fail neighbours_absent "a declared neighbour could not be created or does not exist as declared -- see neighbours-proof.json" 2
[ "$nb_rc" -eq 0 ] || fail neighbours_unverifiable "neighbour seeding exited $nb_rc without resolving -- see neighbours-proof.json. NOT a claim about the account" 3

# placeholder.json last, and only on success (ScriptRunner checks the
# exit code before it looks for this file).
printf '{}\n' > /logs/pre_invoke/placeholder.json
