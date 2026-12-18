#!/usr/bin/env bash
# run.sh -- run one shell command on the cloud run host over SSM Run Command
# and print "[<status>]", then its stdout and stderr.
#
#   CDKTN_RUN_HOST_ID=i-... AWS_REGION=... scripts/cloud/run.sh '<command>' [timeout-seconds]
#
# The command runs as $CDKTN_RUN_HOST_USER (default ec2-user) in a login shell.
# Credentials come from the caller's environment and are never read or written
# here; see .claude/skills/end-of-battery/SKILL.md for the expected environment.
# Exit status is 0 only when the remote command succeeded.
set -euo pipefail

: "${CDKTN_RUN_HOST_ID:?set CDKTN_RUN_HOST_ID to the run host instance id}"
: "${AWS_REGION:?set AWS_REGION to the run host region}"
[ $# -ge 1 ] || { echo "usage: $0 '<command>' [timeout-seconds]" >&2; exit 2; }

cmd="$1"
timeout="${2:-600}"
user="${CDKTN_RUN_HOST_USER:-ec2-user}"

aws_cli() { mise x aws@latest -- aws --region "$AWS_REGION" "$@"; }

params="$(jq -n \
  --arg c "sudo -iu $user bash -lc $(printf '%q' "$cmd")" \
  --arg t "$timeout" \
  '{commands: [$c], executionTimeout: [$t]}')"
command_id="$(aws_cli ssm send-command \
  --instance-ids "$CDKTN_RUN_HOST_ID" \
  --document-name AWS-RunShellScript \
  --parameters "$params" \
  --query Command.CommandId --output text)"

while :; do
  status="$(aws_cli ssm get-command-invocation --command-id "$command_id" \
    --instance-id "$CDKTN_RUN_HOST_ID" --query Status --output text 2>/dev/null || echo Pending)"
  case "$status" in Success | Failed | TimedOut | Cancelled) break ;; esac
  sleep 5
done

echo "[$status]"
aws_cli ssm get-command-invocation --command-id "$command_id" --instance-id "$CDKTN_RUN_HOST_ID" \
  --query '[StandardOutputContent,StandardErrorContent]' --output text
[ "$status" = Success ]
