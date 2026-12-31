#!/usr/bin/env bash
# run-bench.sh — wrapper around `uv run cdktn-bench run` that:
#
# (Flipped from `aws-bench` to `cdktn-bench` on 2026-08-20, DECISIONS.md
#  Amendment 27. `cdktn-bench` is a strict SUPERSET of `aws-bench`, not a
#  replacement: it registers aws-bench's own `start` function object on its own
#  Typer app — `app.command(name="run", ...)(start)` in cdktn_bench/cli.py — so
#  every flag below reaches exactly the same parser it always did. The only
#  behavioural difference is the trial factory:
#      cdktn_bench/trial.py::CdktnTrial.create dispatches on `task.has_steps`;
#      a STEPLESS task returns the UNTOUCHED upstream AwsBenchSingleStepTrial,
#      a [[steps]] task returns CdktnMultiStepTrial.
#  So every existing single-step task runs the byte-identical code path it ran
#  before this flip, and the multi-step tasks the generator now emits stop being
#  refused with upstream's NotImplementedError("multi-step AWS tasks are not yet
#  supported"). `aws-bench` itself stays installed and working; `aws-bench env
#  init/setup/cleanup` are unaffected — cdktn-bench re-exports the same env_app.)
#
#   1. Authenticates Claude Code from an OAuth token file (default
#      ~/.anthropic — an operator-created convention for this repo, NOT an
#      independently verified `claude setup-token` output path; see
#      scripts/lib/resolve-claude-token.sh's header for why), override with
#      $AWS_BENCH_CLAUDE_TOKEN_FILE, forwarding it into the trial as
#      CLAUDE_CODE_OAUTH_TOKEN. Precedence: an already-exported
#      CLAUDE_CODE_OAUTH_TOKEN env var wins outright; otherwise the token
#      file; otherwise nothing is set and ANTHROPIC_API_KEY (if exported)
#      keeps working unchanged. If NEITHER resolves, this script prints a
#      one-line warning to stderr (it does not hard-fail — an operator
#      relying on a credential mechanism this script doesn't know about,
#      e.g. a pre-populated container image, is still possible) rather than
#      silently proceeding to spend AWS/wall-clock time on a trial that will
#      fail at agent auth. See scripts/lib/resolve-claude-token.sh and
#      gates/RECON.md item 1 for the mechanism and evidence this relies on:
#      Harbor's ClaudeCode.run() reads both env vars straight from this
#      process's os.environ at trial-run time and forwards them into the
#      agent container as literal `docker compose exec -e KEY=VALUE` flags —
#      no fork/subclass needed, a wrapper script is sufficient.
#
#   2. Configures the model via -m/--model or $MODEL, default
#      "claude-sonnet-5" (bare Anthropic-API/OAuth naming, NOT Bedrock
#      naming — this script never sets CLAUDE_CODE_USE_BEDROCK /
#      AWS_BEARER_TOKEN_BEDROCK, so ClaudeCode.run() takes the plain-API
#      model-name path unchanged: claude_code.py:1074-1091). Documented
#      alternative: claude-haiku-4-5-20251001.
#
#   3. Surfaces the flags this repo's local-registry.json / local-registry.md
#      invocations need (-k, -o, --path, --scenario-path, --registry-path,
#      -d, --env-name, -l, -a, --yes) with a `jobs/<cell>`-shaped default
#      output dir, and passes everything else through verbatim.
#
#   4. Wires the pre-registered budget cap (docs/iac-abstraction-aws-bench-plan.md
#      Phase 2 item 2 / iac-abstraction-benchmark-prereg.md §4: "MAX_ITERS = 8
#      feedback cycles or MAX_TOKENS per trajectory, whichever first"):
#        - MAX_ITERS (default 100, --max-iters; raised from the prereg's 8 on
#          2026-08-13 by DECISIONS.md Amendment 22 — `--max-turns` counts agent
#          STEPS, not the prereg's feedback CYCLES) maps to Claude Code's real
#          `--max-turns` CLI flag via `--ak max_turns=N` (verified against
#          the installed harbor package,
#          .venv/lib/python*/site-packages/harbor/agents/installed/claude_code.py
#          CLI_FLAGS: CliFlag("max_turns", cli="--max-turns", type="int",
#          env_fallback="CLAUDE_CODE_MAX_TURNS") — this IS the "MAX_ITERS
#          maps to --ak max_turns or the correct claude-code knob" item the
#          build plan flagged as needing verification). Injected early in
#          ARGS so an explicit `--ak max_turns=...` the caller passes via
#          `--`/pass-through still wins (harbor.cli.utils.parse_kwargs
#          builds its dict by iterating the `--ak` list in argv order,
#          later entries overwrite earlier ones for the same key — verified
#          against .venv's harbor/cli/utils.py — so ordering ARGS with the
#          default injected before EXTRA is what makes "explicit override
#          wins" true, not an accident).
#        - MAX_TOKENS (default unset — "pilot-set", per the build plan;
#          Phase 3's whole purpose is to set this from observed pilot
#          distributions, so this script deliberately ships no numeric
#          default) has NO native runtime enforcement knob: the installed
#          harbor ClaudeCode agent's CLI_FLAGS have no total-token-budget
#          flag (only `max_budget_usd`, a cost-not-token cap, and
#          `max_thinking_tokens`, a per-response reasoning cap — neither is
#          a whole-trajectory token budget). MAX_TOKENS is therefore a
#          **post-hoc grading threshold**, not a pre-hoc kill-switch: this
#          script records it to `${JOBS_DIR}/budget.json` alongside
#          MAX_ITERS so `gates/emit_result.py::to_result_row`'s
#          `max_tokens=`/`max_iters=` auto-censoring path (and
#          `metrics/tokens_to_green.py`'s own `--max-tokens`/`--max-iters`)
#          have a single canonical, job-scoped source for the budget that
#          applied, instead of re-deriving it from environment variables
#          that don't outlive the shell that started the job. Also forwarded
#          into the trial's own agent-visible environment as
#          `CDKTN_BENCH_MAX_TOKENS` (`--ae`) purely for in-trial-log
#          provenance/audit-trail purposes — it has no effect on Claude
#          Code's own behavior. As of 2026-08-06, `gates/emit_result.py`'s
#          CLI genuinely reads this file (`--jobs-dir <this JOBS_DIR>`,
#          `read_budget()`) and folds it into the emitted row's
#          auto-censoring — but only when a caller actually invokes
#          `emit_result.py --jobs-dir ... --model ... --harness ...
#          --oracle-version ...` per trial after this script's run
#          completes; there is still no automatic per-job orchestration
#          step in this repo that does that for a real (non-fixture) run
#          (Slice F is still pending). Until that orchestration exists,
#          budget.json is written correctly but only takes effect if the
#          caller wires it in by hand.
#      `--dry-run` prints the resolved MAX_ITERS/MAX_TOKENS values (no file
#      is written in dry-run mode — see the `budget.json` write below, which
#      is skipped entirely on the dry-run path, same as every other real-run
#      side effect this script has).
#
#   5. Pins the Claude Code CLI the trial installs: `--ak version=<pin>`, the
#      pin read from scripts/claude-code.version unless --claude-code-version /
#      CDKTN_CLAUDE_CODE_VERSION overrides it (DECISIONS.md Amendment 57).
#
#   6. Optionally points the same Claude Code harness at an Anthropic-compatible
#      endpoint serving another model (--model-endpoint; docs/runner.md "Model
#      endpoint", DECISIONS.md Amendment 74, the local-model comparison). Off by
#      default; without it the argv is the one every existing row was run with.
#
# This script makes a real (billed) Claude Code call and, via cdktn-bench,
# expects a real AWS account for the scenario side — it does not run
# anything on its own. See mk/rails.mk's `run-smoke` target for the intended
# invocation, and its docstring for why that target is not run as part of
# this slice's verification.
#
# Dry-run: set AWS_BENCH_DRY_RUN=1 (or pass --dry-run) to print the argv
# that would be passed to `uv run cdktn-bench` — with no exec, no token
# resolution side effects visible, and no AWS/Claude calls made — instead of
# running it. Used by test/test_run_bench_wrapper.py to exercise the
# argument-assembly and default logic without a live trial.

set -euo pipefail

# A trace prints the endpoint's URL and token wherever they are read, so it is
# suspended until the arguments say whether this is a --model-endpoint run, and
# stays off for one (test/test_run_bench_wrapper.py, TestModelEndpoint).
_xtrace=0
case "$-" in *x*) _xtrace=1; set +x ;; esac

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
# shellcheck source=lib/resolve-claude-token.sh
source "$REPO_ROOT/scripts/lib/resolve-claude-token.sh"

usage() {
  cat <<'EOF'
Usage: scripts/run-bench.sh [options] [-- extra cdktn-bench run args]

Options (env var alternatives in parentheses; all optional):
  -m, --model MODEL         Model name. Default: claude-sonnet-5. Documented
                             alternative: claude-haiku-4-5-20251001. (MODEL)
  -k, --n-attempts N        Attempts per trial -> cdktn-bench run -k.
  -o, --jobs-dir DIR        Results dir -> cdktn-bench run -o.
                             Default: jobs/<model>.
      --path DIR             Task directory -> cdktn-bench run --path.
      --scenario-path DIR    Scenario directory -> cdktn-bench run --scenario-path.
      --registry-path FILE   Local registry file -> cdktn-bench run --registry-path.
  -d, --dataset NAME[@VER]  Dataset name[@version] -> cdktn-bench run -d.
      --env-name NAME        aws-bench env name -> cdktn-bench run --env-name.
  -l, --n-tasks N            Max tasks -> cdktn-bench run -l.
  -a, --agent NAME           Agent name -> cdktn-bench run -a. Default: claude-code.
      --yes                  Skip cdktn-bench's confirmation prompt.
      --max-iters N          Budget cap: feedback cycles before censoring.
                              Maps to `--ak max_turns=N` (Claude Code's real
                              `--max-turns` flag). Default: 100 (prereg §4's
                              8, raised by DECISIONS.md Amendment 22).
                              Pass 0 or an empty string to skip injecting it
                              entirely (falls back to Claude Code's own
                              default / an explicit --ak you pass yourself).
                              (MAX_ITERS)
      --max-tokens N          Budget cap: total trajectory tokens before
                              censoring. No native harness flag exists for
                              this (see this script's own header) — recorded
                              to `<jobs-dir>/budget.json` for offline
                              censoring by gates/emit_result.py /
                              metrics/tokens_to_green.py, and forwarded as
                              `CDKTN_BENCH_MAX_TOKENS` (--ae) for in-trial
                              provenance only. Default: unset (pilot-set per
                              the build plan — no numeric default is baked
                              in until Phase 3's pilot sets one). (MAX_TOKENS)
      --effort LEVEL         Claude Code reasoning effort: low, medium, high,
                              xhigh or max. Maps to `--ak reasoning_effort=LEVEL`
                              (Harbor passes Claude Code's `--effort LEVEL`).
                              Default: unset ("default"), which adds nothing to
                              the argv. Effort is a cell dimension in the
                              metrics (DECISIONS.md Amendment 54). (EFFORT)
      --claude-code-version X.Y.Z
                             Claude Code CLI version the trial installs. Maps
                              to `--ak version=X.Y.Z` (Harbor installs exactly
                              that release). Default: the pin in
                              scripts/claude-code.version. Applied only with
                              the claude-code agent (DECISIONS.md Amendment
                              57). (CDKTN_CLAUDE_CODE_VERSION)
      --model-endpoint URL   Run Claude Code against an Anthropic-compatible
                              https endpoint instead of Anthropic, with -m (required
                              here) passed through unchanged as the served model id. The
                              bearer token is read from CDKTN_MODEL_ENDPOINT_TOKEN
                              only; there is no flag for it. No Claude credential
                              is resolved or forwarded. Requires the two flags
                              below. See "Model endpoint" further down.
                              (CDKTN_MODEL_ENDPOINT)
      --context-limit N      Tokens of context the endpoint serves per request.
                              No default. (CDKTN_MODEL_CONTEXT_LIMIT)
      --endpoint-label LABEL Name of the served configuration, recorded on
                              every row, e.g. server-version/model/quantisation/
                              slots-x-context. Never a hostname.
                              (CDKTN_MODEL_ENDPOINT_LABEL)
      --no-prebuild          Skip the task-image prebuild below. (CDKTN_PREBUILD=0)
      --no-scenario-preflight
                             Skip the scenario-image build below.
                              (CDKTN_SCENARIO_PREFLIGHT=0)
      --include-tuned        Let a run reach the tuned forms (`*-tuned`,
                              `*-tuned-stale`, `*-pointer` tasks). Without it a `-d`/`--path`
                              run excludes them (`-x`) and a `--path` naming
                              one is refused: they are not in this battery
                              (DECISIONS.md Amendment 65). (CDKTN_INCLUDE_TUNED=1)
      --dry-run              Print the assembled `uv run cdktn-bench` argv and
                              exit, instead of running it. (AWS_BENCH_DRY_RUN=1)
  -h, --help                 Show this help.

Any other argument, or anything after `--`, is forwarded verbatim to
`uv run cdktn-bench run`.

Asset mirror + task-image prebuild: the local asset mirror is served for the
whole run, and every `--include-task-name`/`-i` task is built serially before
it (scripts/prebuild-tasks.sh). Harbor voids a trial whose compose build
exceeds its build timeout (600 s by default), and a cold task build refetches
every pinned binary. Populate the mirror first: `python3
scripts/asset_mirror.py populate` (docs/asset-mirror.md).

Scenario-image pre-flight: before anything else, the setup image of every
scenario the run can use is built on this host with the command aws-bench's
post-trial reset runs (scripts/prebuild-scenarios.sh), and a build failure
refuses the run. The scenarios are the children of --scenario-path, else the
-d dataset's scenarios in --registry-path, else every scenario under
scenarios/.

Token resolution: CLAUDE_CODE_OAUTH_TOKEN env (if already set) takes
precedence over $AWS_BENCH_CLAUDE_TOKEN_FILE (default ~/.anthropic — an
operator-created convention, not a verified `claude setup-token` output
path); if neither resolves, ANTHROPIC_API_KEY (if exported) keeps working
unchanged. If NEITHER CLAUDE_CODE_OAUTH_TOKEN nor ANTHROPIC_API_KEY end up
set, a warning is printed to stderr (the run still proceeds — see
scripts/lib/resolve-claude-token.sh). The token value itself is never
printed by this script, including in --dry-run output.

Model endpoint: with --model-endpoint the trial gets ANTHROPIC_BASE_URL, the
token as ANTHROPIC_AUTH_TOKEN, every Claude Code model role set to -m,
CLAUDE_CODE_MAX_CONTEXT_TOKENS from --context-limit and
CLAUDE_CODE_ATTRIBUTION_HEADER=0. The URL and token reach the runner through
its environment, never its argv, and --dry-run prints neither. The default
jobs dir replaces `/` and `:` in the model id with `-`.

Requires AWS credentials (for the scenario/environment side) and a real
Claude Code credential. Makes a paid Claude Code API call.
EOF
}

MODEL_GIVEN="${MODEL:+1}"
MODEL="${MODEL:-claude-sonnet-5}"
AGENT="claude-code"
N_ATTEMPTS=""
JOBS_DIR=""
TASK_PATH=""
SCENARIO_PATH=""
REGISTRY_PATH=""
DATASET=""
ENV_NAME=""
N_TASKS=""
YES=0
DRY_RUN="${AWS_BENCH_DRY_RUN:-0}"
PREBUILD="${CDKTN_PREBUILD:-1}"
SCENARIO_PREFLIGHT="${CDKTN_SCENARIO_PREFLIGHT:-1}"
INCLUDE_TUNED="${CDKTN_INCLUDE_TUNED:-0}"
# Budget cap (prereg §4): MAX_ITERS defaults to 100 (the pre-registration's own
# 8, raised by DECISIONS.md Amendment 22 — see the note below);
# MAX_TOKENS has deliberately no numeric default (pilot-set, see this
# script's own header) — an unset/empty value means "no MAX_TOKENS recorded
# for this job", not "0".
# Default raised 8 -> 100 (2026-08-13, DECISIONS.md Amendment 22). `--max-turns`
# counts Claude Code AGENT STEPS, not the pre-reg's feedback CYCLES — one cycle
# (author -> deploy -> read error -> amend) is many steps, and a LIVE scenario's
# steps include minutes-long applies, so 8 steps under-budgets badly (the first
# live trial hit error_max_turns at 8). Start large; MAX_TOKENS remains the real
# censoring budget. MONITOR actual turn usage per scenario and TRIM toward 50 if
# 100 proves wasteful — see CLAUDE.md "Turn budget".
MAX_ITERS="${MAX_ITERS:-100}"
MAX_TOKENS="${MAX_TOKENS:-}"
EFFORT="${EFFORT:-}"
CLAUDE_CODE_VERSION="${CDKTN_CLAUDE_CODE_VERSION:-}"
MODEL_ENDPOINT="${CDKTN_MODEL_ENDPOINT:-}"
CONTEXT_LIMIT="${CDKTN_MODEL_CONTEXT_LIMIT:-}"
ENDPOINT_LABEL="${CDKTN_MODEL_ENDPOINT_LABEL:-}"
EXTRA=()

while [ $# -gt 0 ]; do
  case "$1" in
    -m|--model) MODEL="$2"; MODEL_GIVEN=1; shift 2 ;;
    -k|--n-attempts) N_ATTEMPTS="$2"; shift 2 ;;
    -o|--jobs-dir) JOBS_DIR="$2"; shift 2 ;;
    --path) TASK_PATH="$2"; shift 2 ;;
    --scenario-path) SCENARIO_PATH="$2"; shift 2 ;;
    --registry-path) REGISTRY_PATH="$2"; shift 2 ;;
    -d|--dataset) DATASET="$2"; shift 2 ;;
    --env-name) ENV_NAME="$2"; shift 2 ;;
    -l|--n-tasks) N_TASKS="$2"; shift 2 ;;
    -a|--agent) AGENT="$2"; shift 2 ;;
    --yes) YES=1; shift ;;
    --max-iters) MAX_ITERS="$2"; shift 2 ;;
    --max-tokens) MAX_TOKENS="$2"; shift 2 ;;
    --effort) EFFORT="$2"; shift 2 ;;
    --claude-code-version) CLAUDE_CODE_VERSION="$2"; shift 2 ;;
    --model-endpoint) MODEL_ENDPOINT="$2"; shift 2 ;;
    --context-limit) CONTEXT_LIMIT="$2"; shift 2 ;;
    --endpoint-label) ENDPOINT_LABEL="$2"; shift 2 ;;
    --no-prebuild) PREBUILD=0; shift ;;
    --no-scenario-preflight) SCENARIO_PREFLIGHT=0; shift ;;
    --include-tuned) INCLUDE_TUNED=1; shift ;;
    --dry-run) DRY_RUN=1; shift ;;
    -h|--help) usage; exit 0 ;;
    --) shift; EXTRA+=("$@"); break ;;
    *) EXTRA+=("$1"); shift ;;
  esac
done

if [ "$_xtrace" -eq 1 ]; then
  if [ -z "$MODEL_ENDPOINT" ]; then
    set -x
  else
    echo "note: shell tracing is off for a --model-endpoint run" >&2
  fi
fi

# A served model id may hold `/` and `:` ("family:tag"); a colon in the jobs
# path would be read as a separator in the trial's bind mounts.
if [ -n "$MODEL_ENDPOINT" ] && [ -z "$JOBS_DIR" ]; then
  JOBS_DIR="jobs/$(printf '%s' "$MODEL" | tr '/:' '--')"
fi
: "${JOBS_DIR:=jobs/${MODEL}}"

# Effort is a pooling dimension (DECISIONS.md Amendment 54), so --effort is its
# only control: gates/emit_result.py::read_effort reads the row's value back from
# the trial's config.json and launch line, and refuses a row whose sources differ.
case "$EFFORT" in
  ""|default) EFFORT="" ;;
  low|medium|high|xhigh|max) ;;
  *)
    echo "error: --effort/EFFORT must be one of low, medium, high, xhigh, max or default (got '$EFFORT')" >&2
    exit 2
    ;;
esac
# Harbor fills `--effort` from the host's CLAUDE_CODE_EFFORT_LEVEL without
# recording it in the trial's config.json, so an exported one is refused.
if [ -n "${CLAUDE_CODE_EFFORT_LEVEL:-}" ]; then
  echo "error: CLAUDE_CODE_EFFORT_LEVEL is set in this shell; Harbor would apply it to the" \
       "agent without recording it. Unset it and pass --effort instead." >&2
  exit 2
fi
_prev=""
for _arg in ${EXTRA[@]+"${EXTRA[@]}"}; do
  case "$_prev|$_arg" in
    --ak\|reasoning_effort=*|--agent-kwarg\|reasoning_effort=*|\
    --ae\|CLAUDE_CODE_EFFORT_LEVEL=*|--agent-env\|CLAUDE_CODE_EFFORT_LEVEL=*|\
    *\|--ak=reasoning_effort=*|*\|--agent-kwarg=reasoning_effort=*|\
    *\|--ae=CLAUDE_CODE_EFFORT_LEVEL=*|*\|--agent-env=CLAUDE_CODE_EFFORT_LEVEL=*)
      echo "error: set effort with --effort, not '$_prev $_arg'" >&2
      exit 2
      ;;
  esac
  _prev="$_arg"
done

# Without a version Harbor installs whatever Claude Code release is latest at
# trial time, so the agent under test would drift between batteries. The pin
# file is the single source; gates/emit_result.py::read_cli_version reads back
# what actually ran and refuses a row where that differs from the request.
if [ -z "$CLAUDE_CODE_VERSION" ]; then
  CLAUDE_CODE_VERSION="$(tr -d '[:space:]' < "$REPO_ROOT/scripts/claude-code.version")"
fi
if ! [[ "$CLAUDE_CODE_VERSION" =~ ^[0-9]+\.[0-9]+\.[0-9]+$ ]]; then
  echo "error: Claude Code version must be an exact X.Y.Z release (got '$CLAUDE_CODE_VERSION')" >&2
  exit 2
fi
_prev=""
for _arg in ${EXTRA[@]+"${EXTRA[@]}"}; do
  case "$_prev|$_arg" in
    --ak\|version=*|--agent-kwarg\|version=*|*\|--ak=version=*|*\|--agent-kwarg=version=*)
      echo "error: set the Claude Code version with --claude-code-version, not '$_prev $_arg'" >&2
      exit 2
      ;;
  esac
  _prev="$_arg"
done

# --- model endpoint ----------------------------------------------------------
# These names are how gates/emit_result.py::read_model_endpoint recognises an
# endpoint trial, so only this script may set them: a pass-through copy would
# mark a first-party row as an endpoint one, or write the URL into config.json.
_prev=""
for _arg in ${EXTRA[@]+"${EXTRA[@]}"}; do
  case "$_prev|$_arg" in
    --ae\|*|--agent-env\|*) _assignment="$_arg" ;;
    *\|--ae=*|*\|--agent-env=*) _assignment="${_arg#*=}" ;;
    *) _assignment="" ;;
  esac
  case "$_assignment" in
    ANTHROPIC_BASE_URL=*|ANTHROPIC_AUTH_TOKEN=*|\
    CLAUDE_CODE_MAX_CONTEXT_TOKENS=*|CDKTN_BENCH_ENDPOINT_LABEL=*|CDKTN_BENCH_CONTEXT_LIMIT=*)
      echo "error: '${_assignment%%=*}' cannot be passed through to the agent;" \
           "use --model-endpoint, --context-limit and --endpoint-label" >&2
      exit 2
      ;;
  esac
  # Harbor applies a pass-through --ae last, so one of these would send a
  # Claude credential to the endpoint or run a model the row does not name.
  if [ -n "$MODEL_ENDPOINT" ]; then
    case "$_assignment" in
      ANTHROPIC_*=*|CLAUDE_CODE_OAUTH_TOKEN=*|CLAUDE_CODE_USE_*=*|AWS_BEARER_TOKEN_BEDROCK=*|\
      CLAUDE_CODE_SUBAGENT_MODEL=*|CLAUDE_CODE_ATTRIBUTION_HEADER=*)
        echo "error: '${_assignment%%=*}' cannot be passed through to the agent on a" \
             "--model-endpoint run: the wrapper sets the credential and every model role" >&2
        exit 2
        ;;
    esac
  fi
  _prev="$_arg"
done

if [ -z "$MODEL_ENDPOINT" ]; then
  if [ -n "$CONTEXT_LIMIT" ] || [ -n "$ENDPOINT_LABEL" ]; then
    echo "error: --context-limit and --endpoint-label apply only with --model-endpoint" >&2
    exit 2
  fi
  # Harbor forwards a host ANTHROPIC_BASE_URL without recording it, so the rows
  # would carry a price and no sign of the endpoint that served them.
  if [ -n "${ANTHROPIC_BASE_URL:-}" ]; then
    echo "error: ANTHROPIC_BASE_URL is set in this shell; Harbor would apply it to the agent" \
         "without recording it. Unset it, or pass --model-endpoint." >&2
    exit 2
  fi
  resolve_claude_token
else
  case "$MODEL_ENDPOINT" in
    https://?*) ;;
    *) echo "error: --model-endpoint must be an https:// URL (the token is sent to it)" >&2; exit 2 ;;
  esac
  # Without this the default Claude model id would be requested from the
  # endpoint and the rows would land in a first-party jobs dir.
  if [ -z "$MODEL_GIVEN" ]; then
    echo "error: --model-endpoint needs -m, the id the endpoint serves the model under" >&2
    exit 2
  fi
  if [ "$AGENT" != "claude-code" ]; then
    echo "error: --model-endpoint is wired for the claude-code agent only (got -a $AGENT)" >&2
    exit 2
  fi
  if [ -z "${CDKTN_MODEL_ENDPOINT_TOKEN:-}" ]; then
    echo "error: --model-endpoint needs the endpoint's bearer token in \$CDKTN_MODEL_ENDPOINT_TOKEN" >&2
    exit 2
  fi
  if ! [[ "$CONTEXT_LIMIT" =~ ^[1-9][0-9]*$ ]]; then
    echo "error: --model-endpoint needs --context-limit N, the tokens of context the endpoint" \
         "serves per request; there is no default (got '$CONTEXT_LIMIT')" >&2
    exit 2
  fi
  # The label is written to every row, so the host is compared without case
  # and a URL with credentials in it (`user:pass@host`) is not accepted.
  _endpoint_host="${MODEL_ENDPOINT#https://}"
  _endpoint_host="${_endpoint_host%%[/?#]*}"
  case "$_endpoint_host" in
    *@*) echo "error: --model-endpoint must not carry credentials; the token goes in \$CDKTN_MODEL_ENDPOINT_TOKEN" >&2; exit 2 ;;
  esac
  _endpoint_host="$(printf '%s' "${_endpoint_host%%:*}" | tr '[:upper:]' '[:lower:]')"
  if [ -z "$_endpoint_host" ]; then
    echo "error: --model-endpoint names no host" >&2
    exit 2
  fi
  if ! [[ "$ENDPOINT_LABEL" =~ ^[A-Za-z0-9][A-Za-z0-9._/:+-]{0,119}$ ]]; then
    echo "error: --model-endpoint needs --endpoint-label, 1-120 characters of" \
         "letters, digits and . _ / : + - naming the served configuration" >&2
    exit 2
  fi
  case "$(printf '%s' "$ENDPOINT_LABEL" | tr '[:upper:]' '[:lower:]')" in
    *"$_endpoint_host"*|*://*)
      echo "error: --endpoint-label is written to every row and must not name the endpoint's host" >&2
      exit 2
      ;;
  esac
  # Harbor's Bedrock mode rewrites the model id and forwards AWS credentials.
  if [ -n "${CLAUDE_CODE_USE_BEDROCK:-}" ] || [ -n "${AWS_BEARER_TOKEN_BEDROCK:-}" ]; then
    echo "error: CLAUDE_CODE_USE_BEDROCK/AWS_BEARER_TOKEN_BEDROCK are set in this shell;" \
         "unset them for a --model-endpoint run" >&2
    exit 2
  fi
  # Harbor sends CLAUDE_CODE_OAUTH_TOKEN and ANTHROPIC_API_KEY wherever
  # ANTHROPIC_BASE_URL points, and prefers the API key over the endpoint's own
  # token, so a Claude credential left in this shell would reach a third party.
  # Harbor reads the URL from this process's environment: only then does it
  # keep the model id whole and point every model alias at it.
  unset CLAUDE_CODE_OAUTH_TOKEN ANTHROPIC_API_KEY
  export ANTHROPIC_BASE_URL="$MODEL_ENDPOINT"
  export ANTHROPIC_AUTH_TOKEN="$CDKTN_MODEL_ENDPOINT_TOKEN"
fi

# Neither credential resolved: warn (stderr, not stdout — never mixed into
# --dry-run's argv/status output) but don't hard-fail. ANTHROPIC_API_KEY is
# checked here too even though resolve_claude_token never touches it,
# because the trial is only truly credential-less if BOTH are absent — this
# is the one place that knows about both, so it's the one place that can
# make that call. Without this, a trial proceeds to resolve the AWS
# environment and build/start the agent container (real AWS work, real
# wall-clock) only to fail at `claude --print` auth with zero prior signal.
if [ -z "$MODEL_ENDPOINT" ] && [ -z "${CLAUDE_CODE_OAUTH_TOKEN:-}" ] && [ -z "${ANTHROPIC_API_KEY:-}" ]; then
  echo "warn: no Claude credential resolved (checked \$CLAUDE_CODE_OAUTH_TOKEN," \
       "\$AWS_BENCH_CLAUDE_TOKEN_FILE=${AWS_BENCH_CLAUDE_TOKEN_FILE:-$HOME/.anthropic}," \
       "\$ANTHROPIC_API_KEY); the trial will fail at agent auth" >&2
fi

ARGS=(run -a "$AGENT" -m "$MODEL" -o "$JOBS_DIR")
[ -n "$N_ATTEMPTS" ] && ARGS+=(-k "$N_ATTEMPTS")
[ -n "$TASK_PATH" ] && ARGS+=(--path "$TASK_PATH")
[ -n "$SCENARIO_PATH" ] && ARGS+=(--scenario-path "$SCENARIO_PATH")
[ -n "$REGISTRY_PATH" ] && ARGS+=(--registry-path "$REGISTRY_PATH")
[ -n "$DATASET" ] && ARGS+=(-d "$DATASET")
[ -n "$ENV_NAME" ] && ARGS+=(--env-name "$ENV_NAME")
[ -n "$N_TASKS" ] && ARGS+=(-l "$N_TASKS")
[ "$YES" -eq 1 ] && ARGS+=(--yes)
# The battery is the empty-equipping cells: the tuned forms stay generated and
# gated but are never enumerated into a run unless --include-tuned asks for them.
# Patterns mirror generator/gen.py::task_basename's level suffixes.
TUNED_TASK_PATTERNS=("*-tuned" "*-tuned-stale" "*-pointer")
if [ "$INCLUDE_TUNED" != "1" ]; then
  case "$(basename "${TASK_PATH%/}")" in
    *-tuned|*-tuned-stale|*-pointer)
      echo "REFUSED: --path $TASK_PATH is a tuned form, which this battery excludes" >&2
      echo "(DECISIONS.md Amendment 65). Pass --include-tuned to run it on purpose." >&2
      exit 2
      ;;
  esac
  if [ -n "$DATASET" ] || [ -n "$TASK_PATH" ]; then
    for _pattern in "${TUNED_TASK_PATTERNS[@]}"; do
      ARGS+=(-x "$_pattern")
    done
  fi
fi
# MAX_ITERS -> Claude Code's real --max-turns flag, injected BEFORE EXTRA so
# an explicit `--ak max_turns=...` the caller passes via `--`/pass-through
# still wins (see this script's header for the parse_kwargs override-order
# citation). "0" or "" skips injection entirely (falls back to Claude Code's
# own default, or an explicit --ak the caller supplies).
if [ -n "$MAX_ITERS" ] && [ "$MAX_ITERS" != "0" ]; then
  ARGS+=(--ak "max_turns=$MAX_ITERS")
fi
# MAX_TOKENS has no native harness flag (see header) -- forwarded only as an
# agent-visible env var for in-trial provenance; the actual censoring
# threshold is recorded to budget.json below, which is the value
# gates/emit_result.py / metrics/tokens_to_green.py actually read.
[ -n "$MAX_TOKENS" ] && ARGS+=(--ae "CDKTN_BENCH_MAX_TOKENS=$MAX_TOKENS")
# Unset effort adds nothing, so a default-effort run keeps the argv every
# pre-effort row was produced with.
[ -n "$EFFORT" ] && ARGS+=(--ak "reasoning_effort=$EFFORT")
# `version` is the agent's own release, so another agent must not receive it.
[ "$AGENT" = "claude-code" ] && ARGS+=(--ak "version=$CLAUDE_CODE_VERSION")
# Harbor enables Claude Code's auto-backgrounding of slow commands, but it runs
# the CLI in print mode, where the turn ends when the model stops and every
# background task is killed with it, so a deploy moved to the background can
# never be awaited. Agent commands therefore run in the foreground, with a
# Bash timeout long enough for a real deploy: Claude Code's default is 120 s,
# and a destroy-first security-group replacement retries for terraform's
# 15 min delete timeout before it fails. Both fit the 3600 s agent phase.
# CLAUDE_CODE_DISABLE_BACKGROUND_TASKS is the switch the CLI reads (2.1.266);
# Harbor's FORCE_AUTO_BACKGROUND_TASKS/ENABLE_BACKGROUND_TASKS are not read
# by it. DECISIONS.md Amendment 38, foreground-only agent commands.
ARGS+=(--ae "CLAUDE_CODE_DISABLE_BACKGROUND_TASKS=1")
ARGS+=(--ae "BASH_DEFAULT_TIMEOUT_MS=1800000" --ae "BASH_MAX_TIMEOUT_MS=3000000")
if [ -n "$MODEL_ENDPOINT" ]; then
  # Single-quoted on purpose: Harbor resolves the `${VAR}` template from the
  # runner's environment, so the token is in no argv and config.json keeps the
  # template. Harbor alone would deliver the token only as an API key header.
  # shellcheck disable=SC2016
  ARGS+=(--ae 'ANTHROPIC_AUTH_TOKEN=${ANTHROPIC_AUTH_TOKEN}')
  # Harbor maps the sonnet/opus/haiku aliases and the subagent model to -m;
  # this is the one remaining role that would otherwise name a Claude model.
  ARGS+=(--ae "ANTHROPIC_SMALL_FAST_MODEL=$MODEL")
  ARGS+=(--ae "CLAUDE_CODE_MAX_CONTEXT_TOKENS=$CONTEXT_LIMIT")
  ARGS+=(--ae "CLAUDE_CODE_ATTRIBUTION_HEADER=0")
  # Harbor redacts any variable whose name holds TOKEN when it writes
  # config.json, so the limit and the label are recorded under these two names,
  # which gates/emit_result.py::read_model_endpoint reads back for the row.
  ARGS+=(--ae "CDKTN_BENCH_ENDPOINT_LABEL=$ENDPOINT_LABEL")
  ARGS+=(--ae "CDKTN_BENCH_CONTEXT_LIMIT=$CONTEXT_LIMIT")
fi
# bash 3.2 (macOS system bash) treats "${EXTRA[@]}" on a genuinely empty
# array as an unbound-variable error under `set -u`; guard with a length
# check instead of relying on the bash-4.4+ ${arr[@]:-} safe-expansion.
if [ "${#EXTRA[@]}" -gt 0 ]; then
  ARGS+=("${EXTRA[@]}")
fi

# --- Runtime holdout-equipping guard (2026-08-06 fix: "The holdout guard
# misses the only two placements that actually equip an agent" -- part (b))
# ----------------------------------------------------------------------
# generator/gen.py::enforce_no_holdout_equipping only ever sees equipping
# material physically shipped inside a GENERATED task directory -- it has
# no visibility into --skill/--mcp-config passed straight through on the
# cdktn-bench CLI (harbor's real equipping knobs, gates/equipping.py's own
# docstring: "take a file/dir of any name"), which this script's own EXTRA
# catch-all forwards verbatim. This is the CLI-argument counterpart of that
# same rule (prereg §7.1 / DECISIONS.md Amendment 10): refuse outright if
# any --skill/--mcp-config is present in the assembled ARGS AND the task(s)
# being targeted (best-effort, from --path/-d) resolve to a HOLDOUT-split
# scenario. Runs on the --dry-run path too (before the dry-run exit below)
# so this is testable/verifiable without a real trial.
#
# KNOWN LIMITATION (not exhaustive): a bare `--registry-path`/`-d` dataset
# invocation with no `-l`/task filter that resolves to MULTIPLE tasks
# across MULTIPLE scenarios cannot be statically narrowed down to "which
# scenario(s)" from argv alone -- this guard only recognizes a spec id it
# can extract from `--path`'s basename (`<spec-id>-<arm-dirname>`, this
# repo's own generator/gen.py::task_dir() convention) or from `-d`'s
# dataset name. It is a real, additional guard, not a substitute for
# gates/equipping.py::compute_equipping_hash folding externally-supplied
# equipping into the hash (see budget.json's own `cli_equipping` field
# below, which is the other half of this fix).
CLI_EQUIP_FLAGS=()
_i=0
while [ "$_i" -lt "${#ARGS[@]}" ]; do
  case "${ARGS[$_i]}" in
    --skill|--mcp-config)
      _next=$((_i + 1))
      CLI_EQUIP_FLAGS+=("${ARGS[$_i]}=${ARGS[$_next]:-}")
      ;;
  esac
  _i=$((_i + 1))
done

if [ "${#CLI_EQUIP_FLAGS[@]}" -gt 0 ]; then
  CANDIDATE_SPEC_IDS=()
  for _base in "$(basename "${TASK_PATH:-.}")" "${DATASET%@*}"; do
    [ -z "$_base" ] || [ "$_base" = "." ] && continue
    # An EQUIPPING level suffix comes off first: a task dir is
    # `<spec-id>-<arm-dirname>[-<level>]` (generator/gen.py::task_basename), and a
    # tuned task is exactly the invocation this guard exists to catch.
    for _level in -tuned-stale -tuned -pointer; do
      case "$_base" in
        *"$_level") _base="${_base%"$_level"}" ;;
      esac
    done
    for _suffix in -awscdk -hcl-raw -hcl-modules -terraconstructs -bridge; do
      case "$_base" in
        *"$_suffix") CANDIDATE_SPEC_IDS+=("${_base%"$_suffix"}") ;;
      esac
    done
    CANDIDATE_SPEC_IDS+=("$_base") # in case the caller passed the bare spec id
  done

  # bash 3.2 (macOS system bash) treats "${CANDIDATE_SPEC_IDS[@]}" on a
  # genuinely empty array as an unbound-variable error under `set -u` (the
  # same trap this file already guards against for EXTRA above). When
  # neither --path nor -d/--dataset resolves to a recognizable spec id
  # (the documented KNOWN LIMITATION above), CANDIDATE_SPEC_IDS is
  # legitimately empty -- skip the loop rather than expand the array.
  if [ "${#CANDIDATE_SPEC_IDS[@]}" -gt 0 ]; then
    for _spec_id in "${CANDIDATE_SPEC_IDS[@]}"; do
      _group="$(cd "$REPO_ROOT" && uv run python -c '
import sys
sys.path.insert(0, "generator")
from split import spec_group
try:
    g = spec_group(sys.argv[1])
except FileNotFoundError:
    g = None
print(g or "")
' "$_spec_id" 2>/dev/null)" || {
        echo "REFUSED: could not classify scenario '$_spec_id' against specs/split.yaml" >&2
        echo "(the uv lookup failed), so equipping it cannot be shown to be off holdout." >&2
        exit 1
      }
      if [ "$_group" = "holdout" ]; then
        echo "REFUSED: --skill/--mcp-config equipping (${CLI_EQUIP_FLAGS[*]}) targets" >&2
        echo "scenario '$_spec_id', which is assigned to the HOLDOUT split" >&2
        echo "(specs/split.yaml). Per prereg §7.1 / DECISIONS.md Amendment 10, tuned" >&2
        echo "equipping must never be run against a holdout scenario via CLI" >&2
        echo "passthrough -- this is the CLI-argument counterpart of" >&2
        echo "generator/gen.py::enforce_no_holdout_equipping." >&2
        exit 1
      fi
    done
  fi
fi

# The scenario dirs the run can use, one per line, relative to the repo root
# the runner is started from.
discover_scenario_dirs() {
  local d
  if [ -n "$SCENARIO_PATH" ]; then
    for d in "${SCENARIO_PATH%/}"/*/; do
      [ -f "${d}scenario/Dockerfile" ] && printf '%s\n' "${d%/}"
    done
  elif [ -n "$REGISTRY_PATH" ] && [ -n "$DATASET" ]; then
    python3 -c '
import json, sys
path, ref = sys.argv[1:]
name, _, version = ref.partition("@")
for ds in json.load(open(path)):
    if ds.get("name") == name and version in ("", ds.get("version")):
        for scenario in ds.get("scenarios", []):
            print(scenario["path"])
' "$REGISTRY_PATH" "$DATASET"
  else
    for d in scenarios/*/; do
      [ -f "${d}scenario/Dockerfile" ] && printf '%s\n' "${d%/}"
    done
  fi
  return 0
}

PREFLIGHT_SCENARIOS=()
if [ "$SCENARIO_PREFLIGHT" = "1" ]; then
  _listed="$(cd "$REPO_ROOT" && discover_scenario_dirs)" || {
    echo "REFUSED: could not list the scenarios of this run from" \
         "${REGISTRY_PATH:-$SCENARIO_PATH} for the scenario-image pre-flight" >&2
    exit 1
  }
  while IFS= read -r _dir; do
    [ -n "$_dir" ] && PREFLIGHT_SCENARIOS+=("$_dir")
  done <<< "$_listed"
fi

if [ "$DRY_RUN" = "1" ]; then
  # Print argv only — never the resolved token, and CLAUDE_CODE_OAUTH_TOKEN
  # is an env var, not an argv entry, so it can't leak here by construction.
  # One arg per line so tests can assert on exact tokens without a shell
  # re-parse. No budget.json is written on this path -- dry-run has no file
  # side effects, full stop (see this script's header).
  printf 'uv run cdktn-bench'
  printf ' %s' "${ARGS[@]}"
  printf '\n'
  printf 'CLAUDE_CODE_OAUTH_TOKEN_SET=%s\n' "$([ -n "${CLAUDE_CODE_OAUTH_TOKEN:-}" ] && echo 1 || echo 0)"
  printf 'MAX_ITERS=%s\n' "$MAX_ITERS"
  printf 'MAX_TOKENS=%s\n' "$MAX_TOKENS"
  printf 'EFFORT=%s\n' "${EFFORT:-default}"
  printf 'CLAUDE_CODE_VERSION=%s\n' "$CLAUDE_CODE_VERSION"
  printf 'SCENARIO_PREFLIGHT=%s\n' "${PREFLIGHT_SCENARIOS[*]+${PREFLIGHT_SCENARIOS[*]}}"
  if [ -n "$MODEL_ENDPOINT" ]; then
    printf 'MODEL_ENDPOINT=<redacted>\n'
    printf 'MODEL_ENDPOINT_TOKEN=<redacted>\n'
    printf 'CONTEXT_LIMIT=%s\n' "$CONTEXT_LIMIT"
    printf 'ENDPOINT_LABEL=%s\n' "$ENDPOINT_LABEL"
  fi
  exit 0
fi

cd "$REPO_ROOT"

# --- scenario-image pre-flight ------------------------------------------------
# aws-bench's post-trial reset builds the scenario image the first time it
# runs, after the first trial. A host that cannot build it fails every reset
# and voids every mutating trial; building here refuses the run instead.
if [ "$SCENARIO_PREFLIGHT" = "1" ]; then
  if [ "${#PREFLIGHT_SCENARIOS[@]}" -gt 0 ]; then
    echo "==> pre-flight: building ${#PREFLIGHT_SCENARIOS[@]} scenario image(s) before the run"
    ./scripts/prebuild-scenarios.sh "${PREFLIGHT_SCENARIOS[@]}" || exit 1
  else
    echo "warn: no local scenario found for the scenario-image pre-flight; skipped" >&2
  fi
fi

# Record the resolved budget alongside the job's own results so
# gates/emit_result.py / metrics/tokens_to_green.py have one canonical,
# job-scoped source for what MAX_ITERS/MAX_TOKENS applied -- env vars don't
# outlive this shell, and re-deriving the budget from --ak max_turns=N deep
# inside each trial's own config.json is exactly the kind of silent-drift
# risk DECISIONS.md's equipping-hash rationale already warns about for other
# fields. `null` (not a bare empty string) for an unset MAX_TOKENS so the
# file is valid JSON either way.
mkdir -p "$JOBS_DIR"
MAX_TOKENS_JSON="null"
[ -n "$MAX_TOKENS" ] && MAX_TOKENS_JSON="$MAX_TOKENS"
# `cli_equipping` (2026-08-06 fix, "the holdout guard misses ... part (b)"):
# any --skill/--mcp-config passed via CLI passthrough (see the holdout
# guard above, which already refused a HOLDOUT-scenario invocation before
# reaching here) is invisible to gates.equipping.compute_equipping_hash
# (which only ever rglobs the task_dir it's given) -- recording it here
# means a caller emitting a result row for this job CAN fold it into that
# trial's `extra_cfg` (gates/emit_result.py's `--extra-cfg`), so a
# tuned-vs-empty comparison never silently treats two trials as
# equipping-identical when one carried extra CLI-supplied skills/MCP
# config the other didn't. Folding it in automatically would need this
# script itself to call gates/emit_result.py per trial, which it does not
# do (Slice F, still pending) -- see this file's own MAX_TOKENS section
# above for the same "recorded correctly, wired in by hand" caveat.
# Recorded as CONTENT digests, never as the flag's path: two different files at
# one path hashed alike while this held the flag string, so a tuned row could be
# mislabelled (gates/equipping.py::cli_equipping_digests, DECISIONS.md
# Amendment 47).
CLI_EQUIPPING_JSON="[]"
if [ "${#CLI_EQUIP_FLAGS[@]}" -gt 0 ]; then
  CLI_EQUIPPING_JSON="$(uv run python -c '
import json, sys
sys.path.insert(0, ".")
from gates.equipping import cli_equipping_digests
print(json.dumps(cli_equipping_digests(sys.argv[1:])))
' "${CLI_EQUIP_FLAGS[@]}")"
fi
printf '{\n  "max_iters": %s,\n  "max_tokens": %s,\n  "cli_equipping": %s\n}\n' \
  "${MAX_ITERS:-null}" "$MAX_TOKENS_JSON" "$CLI_EQUIPPING_JSON" > "$JOBS_DIR/budget.json"

# --- bridge arm packages ------------------------------------------------------
# Harbor builds a task image itself when a layer is missing, so the bridge arm's
# git-ignored packages must be in the task's build context even without a
# prebuild. A run whose task set holds a bridge task refuses to start without
# them; any other run neither needs nor touches them.
uv run python scripts/bridge_tarballs.py stage --for-run "${ARGS[@]}" || exit 1

# --- asset mirror + task-image prebuild -------------------------------------
# Harbor voids a trial whose compose build exceeds its build timeout, and a
# task's environment/Dockerfile embeds its arm's Dockerfile verbatim: every
# pinned binary is refetched on a cold build. The mirror answers those fetches
# from disk, and it stays up for the WHOLE run, not just the prebuild -- Harbor
# builds a task image itself whenever a layer is missing, and that build probes
# the same port. Prebuilding warms the cache; the mirror is what keeps a cache
# miss cheap.
MIRROR_PID="$(./scripts/asset-mirror-up.sh)"
trap '[ -n "$MIRROR_PID" ] && kill "$MIRROR_PID" 2>/dev/null || true' EXIT

# Only the tasks named by --include-task-name/-i are prebuilt; a run that names
# none is left alone, because prebuilding the whole dataset costs more than it
# saves. The sha256 pins still gate every mirrored file -- docs/asset-mirror.md.
if [ "$PREBUILD" = "1" ]; then
  PREBUILD_TASKS=()
  _i=0
  while [ "$_i" -lt "${#ARGS[@]}" ]; do
    case "${ARGS[$_i]}" in
      -i|--include-task-name) PREBUILD_TASKS+=("${ARGS[$((_i + 1))]:-}") ;;
    esac
    _i=$((_i + 1))
  done
  if [ "${#PREBUILD_TASKS[@]}" -gt 0 ]; then
    echo "==> prebuilding ${#PREBUILD_TASKS[@]} task image(s) before the run"
    ./scripts/prebuild-tasks.sh "${PREBUILD_TASKS[@]}"
  fi
fi

# Not `exec`: the EXIT trap above has to outlive the runner to stop the mirror.
uv run cdktn-bench "${ARGS[@]}"
