---
name: end-of-battery
description: Close out a battery that ran on the cloud run host - verify it finished, pack and copy the job dirs back, emit and merge result rows, build the report with the activity breakdown, stop (never terminate) the instance, and report totals, per-form results, voids, the cost ratio against hcl-raw and run-host hours. Use when a battery or a re-run on the cloud run host has finished or is expected to have finished.
---

# End of battery

The procedure after a battery (or a re-run of part of one) on the cloud run
host. Every step is read-only towards AWS except stopping the instance.

## Needs the owner's go, always

- Starting, re-running or cancelling live trials, and killing a runner process.
- `aws-bench env cleanup`/`setup`, clearing a contamination flag, any reset.
- `git push`, commits on the run host, editing its checkout.
- Terminating the instance or deleting volumes, snapshots or the transfer dir.

Stopping the instance (step 6) is part of this procedure; terminating never is.

## Stop and report instead of continuing when

- a `cdktn-bench run` process is still alive on the host;
- a trial dir has no `result.json` (`battery_status.py` exits 1);
- an exception type appears that is neither a known void cause
  (`ResetFailedError`, `AccountContaminatedError`) nor already explained;
- the copied archive fails its sha256 check after the download retries;
- `emit_job_rows.py` reports any `FAIL` row, or `merge_rows.py` refuses;
- credentials are refused or expire (an operator may need to unlock a keychain).

## Environment

On the operator machine, run from the repo root:

- `CDKTN_RUN_HOST_ID` (instance id) and `AWS_REGION` (its region) exported.
- Short-lived credentials for the account hosting the instance, present only in
  the environment of the process that runs the script: a wrapper that assumes a
  role into that account and `exec`s its arguments, itself run under the
  management credentials (CLAUDE.md "Live runs"). Never write credentials to a
  file, never print them, never run boto at DEBUG.
- The `aws` CLI through mise (`mise x aws@latest -- aws`), the SSM
  session-manager plugin, `jq`, `nc`, `curl`, `shasum`.
- `$SCRATCH`: a local scratch dir outside the repo for the transfer parts.

On the host: the checkout at `~/cdktn-bench`, job dirs under
`~/cdktn-bench/jobs/<job>/<run>/`, the run log at `~/<job>.log`. If the host's
checkout has no `scripts/cloud/`, send a script's body instead of its path, e.g.
`run.sh "echo $(base64 < scripts/cloud/battery_status.py | tr -d '\n') | base64 -d | python3 - <run-dir>"`.

`scripts/cloud/run.sh '<cmd>'` prints `[<status>]` then the output; SSM keeps
at most 24,000 characters of it, so keep remote output short.

## 1. Verify the run finished

```
scripts/cloud/wait.sh '~/<job>.log'          # blocks until no runner is alive, then tails the log
scripts/cloud/run.sh 'pgrep -fc "[c]dktn-bench run" || true'      # must print 0
scripts/cloud/run.sh 'cd ~/cdktn-bench && python3 scripts/cloud/battery_status.py jobs/<job>/*/'
```

`battery_status.py` prints one line per task (reward and exception counts),
the exception counts by type, a `VOID <type> <trial> | <message>` line for every
`ResetFailedError`/`AccountContaminatedError`, any `UNFINISHED` trial, and the
summed agent cost. Keep that output for the report.

## 2. Pack and copy back

```
scripts/cloud/run.sh 'cd ~/cdktn-bench && scripts/cloud/pack.sh <job>.tgz ~/cdktn-bench/jobs <job> [<rerun-job> ...] -- ~/<job>.log'
scripts/cloud/pull.sh "$SCRATCH/xfer" <job>.tgz <job>.log
```

`pack.sh` refuses while a runner is alive, writes 4 MiB parts plus `parts.sha`
and serves them on the host's loopback only. `pull.sh` fetches through an SSM
port forward, retries stalled parts, verifies every part and joins them; it
prints the archive's sha256, which must equal the one `pack.sh` printed. Then
unpack into `jobs/`, refusing to overwrite a run dir that already exists
locally:

```
tar tzf "$SCRATCH/xfer/<job>.tgz" | cut -d/ -f1-2 | sort -u   # check none exists under jobs/
tar xzf "$SCRATCH/xfer/<job>.tgz" -C jobs/
cp "$SCRATCH/xfer/<job>.log" jobs/<job>/
scripts/cloud/run.sh 'pkill -f "http.server 8765" || true'
```

## 3. Emit rows

The oracle version is the commit the host ran at:
`scripts/cloud/run.sh 'git -C ~/cdktn-bench rev-parse --short HEAD'`.

```
env -u NODE_OPTIONS uv run python metrics/emit_job_rows.py jobs/<job>/<run> \
    --out-dir jobs/<job>/rows --oracle-version <sha>
```

Each re-run job gets its own `jobs/<rerun-job>/rows` the same way. Any `FAIL`
line is a stop condition.

## 4. Merge re-runs

```
uv run python metrics/merge_rows.py jobs/<job>/rows jobs/<rerun-1>/rows [jobs/<rerun-2>/rows ...] \
    --out-dir jobs/<job>/rows-merged
```

The rule (implemented, tested in `metrics/test_merge_rows.py`): a re-run row
replaces one void row of the same task; rows whose `workspace_seed_sha256`
differs are never pooled, so a re-run against a changed seed replaces the whole
spec's rows on every arm, and the script prints `whole spec replaced: ...`.
Say so in the report. Originals stay in each job's own `rows/`. Pass the re-run
dirs oldest first. Skip this step when there was no re-run.

## 5. Build the report

```
uv run python metrics/tokens_to_green.py jobs/<job>/rows-merged --out-dir jobs/<job>/report-merged \
    --jobs-dir jobs/<job> [--jobs-dir jobs/<rerun-job> ...]
```

`--jobs-dir` adds each form's activity breakdown; every row's trial dir must be
under one of them, or the cell shows fewer traced than valid trials.

## 6. Stop the instance

```
mise x aws@latest -- aws ec2 describe-instances --instance-ids "$CDKTN_RUN_HOST_ID" --region "$AWS_REGION" \
    --query 'Reservations[0].Instances[0].[State.Name,LaunchTime]' --output text
mise x aws@latest -- aws ec2 stop-instances --instance-ids "$CDKTN_RUN_HOST_ID" --region "$AWS_REGION"
mise x aws@latest -- aws ec2 wait instance-stopped --instance-ids "$CDKTN_RUN_HOST_ID" --region "$AWS_REGION"
```

`LaunchTime` is the last start; run-host hours are from it to the stop. Never
`terminate-instances`.

## 7. Report to the owner

- **Totals:** trials, finished, valid, void, rows written and merged, agent cost.
- **Per form** (from `benchmark.md`, one table per scenario form, never pooled):
  arm, n valid, success rate with Wilson CI, output tokens to green, cost to
  green, and the activity breakdown's turns, lib-read calls and lib-read text.
- **Voids with cause:** each `VOID` line grouped by type and shard account, and
  which re-run replaced it; any whole-spec replacement and why.
- **Cost ratio:** the "Cost against hcl-raw" table per form (median ratio,
  scenarios cheaper).
- **Run-host hours** and the instance state (`stopped`).
- What is left for the owner: re-runs of remaining voids, contamination
  cleanup, pushes.
