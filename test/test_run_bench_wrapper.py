"""Unit tests for scripts/run-bench.sh's argument assembly and model/token
wiring, exercised entirely via --dry-run (AWS_BENCH_DRY_RUN=1): the script
prints the argv it would pass to `uv run cdktn-bench` and a
CLAUDE_CODE_OAUTH_TOKEN_SET flag, then exits — no `uv`, `cdktn-bench`, AWS
account, or Claude Code call is ever touched by these tests.

The runner was flipped `aws-bench` -> `cdktn-bench` on 2026-08-20
(DECISIONS.md Amendment 27): the CLI is a strict superset (same `start`
function object, same flags), and only the trial factory differs —
`cdktn_bench.trial.CdktnTrial.create` sends a stepless task down the
untouched upstream single-step path and a `[[steps]]` task down
`CdktnMultiStepTrial`. `test_exec_target_is_cdktn_bench` below pins the flip
so a silent revert to `aws-bench` (which refuses every multi-step task with
NotImplementedError) fails here rather than at the next live run.
"""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
RUN_BENCH = REPO_ROOT / "scripts" / "run-bench.sh"
PINNED_CLI_VERSION = (REPO_ROOT / "scripts" / "claude-code.version").read_text().strip()


def run_dry(
    args: list[str],
    *,
    env: dict[str, str],
    tmp_path: Path,
) -> subprocess.CompletedProcess[str]:
    base_env = {
        "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
        "HOME": str(tmp_path),
        # A mise-shimmed uv refuses to run when HOME hides its trust records.
        "MISE_TRUSTED_CONFIG_PATHS": str(Path.home()),
    }
    full_env = {**base_env, **env}
    return subprocess.run(
        ["bash", str(RUN_BENCH), "--dry-run", *args],
        cwd=REPO_ROOT,
        env=full_env,
        capture_output=True,
        text=True,
        timeout=10,
    )


class TestModelDefaulting:
    def test_default_model_is_claude_sonnet_5(self, tmp_path: Path) -> None:
        proc = run_dry([], env={}, tmp_path=tmp_path)

        assert proc.returncode == 0, proc.stderr
        assert " -m claude-sonnet-5 " in proc.stdout

    def test_model_env_var_overrides_default(self, tmp_path: Path) -> None:
        proc = run_dry(
            [], env={"MODEL": "claude-haiku-4-5-20251001"}, tmp_path=tmp_path
        )

        assert proc.returncode == 0, proc.stderr
        assert " -m claude-haiku-4-5-20251001 " in proc.stdout

    def test_model_flag_overrides_env_var(self, tmp_path: Path) -> None:
        proc = run_dry(
            ["--model", "claude-haiku-4-5-20251001"],
            env={"MODEL": "claude-sonnet-5"},
            tmp_path=tmp_path,
        )

        assert proc.returncode == 0, proc.stderr
        assert " -m claude-haiku-4-5-20251001 " in proc.stdout

    def test_short_model_flag_works(self, tmp_path: Path) -> None:
        proc = run_dry(
            ["-m", "claude-haiku-4-5-20251001"], env={}, tmp_path=tmp_path
        )

        assert proc.returncode == 0, proc.stderr
        assert " -m claude-haiku-4-5-20251001 " in proc.stdout

    def test_no_bedrock_naming_by_default(self, tmp_path: Path) -> None:
        """The default model string must be the bare Anthropic-API/OAuth
        name, not a Bedrock-style `global.anthropic.*` ARN-ish string —
        this script never sets CLAUDE_CODE_USE_BEDROCK /
        AWS_BEARER_TOKEN_BEDROCK, so ClaudeCode.run() takes the plain-API
        model-name path (claude_code.py:1074-1091)."""
        proc = run_dry([], env={}, tmp_path=tmp_path)

        assert proc.returncode == 0, proc.stderr
        assert "global.anthropic." not in proc.stdout
        assert "anthropic.claude" not in proc.stdout


class TestJobsDirDefaulting:
    def test_default_jobs_dir_is_derived_from_model(self, tmp_path: Path) -> None:
        proc = run_dry([], env={}, tmp_path=tmp_path)

        assert proc.returncode == 0, proc.stderr
        assert " -o jobs/claude-sonnet-5" in proc.stdout

    def test_explicit_jobs_dir_flag_wins(self, tmp_path: Path) -> None:
        proc = run_dry(
            ["-o", "jobs/custom-cell"], env={}, tmp_path=tmp_path
        )

        assert proc.returncode == 0, proc.stderr
        assert " -o jobs/custom-cell" in proc.stdout
        assert "jobs/claude-sonnet-5" not in proc.stdout

    def test_long_jobs_dir_flag(self, tmp_path: Path) -> None:
        proc = run_dry(
            ["--jobs-dir", "jobs/another-cell"], env={}, tmp_path=tmp_path
        )

        assert proc.returncode == 0, proc.stderr
        assert " -o jobs/another-cell" in proc.stdout


class TestLocalRegistryFlagsSurfaced:
    """The flags local-registry.md's documented invocations need must all
    reach `uv run cdktn-bench run` unchanged."""

    def test_scenario_path_and_task_path(self, tmp_path: Path) -> None:
        proc = run_dry(
            ["--scenario-path", "./scenarios", "--path", "./tasks/anchor"],
            env={},
            tmp_path=tmp_path,
        )

        assert proc.returncode == 0, proc.stderr
        assert "--scenario-path ./scenarios" in proc.stdout
        assert "--path ./tasks/anchor" in proc.stdout

    def test_registry_path_and_dataset(self, tmp_path: Path) -> None:
        proc = run_dry(
            [
                "--registry-path",
                "./local-registry.json",
                "-d",
                "cdktn-bench-anchor@0.1.0",
            ],
            env={},
            tmp_path=tmp_path,
        )

        assert proc.returncode == 0, proc.stderr
        assert "--registry-path ./local-registry.json" in proc.stdout
        assert "-d cdktn-bench-anchor@0.1.0" in proc.stdout

    def test_env_name_n_tasks_n_attempts_yes(self, tmp_path: Path) -> None:
        proc = run_dry(
            [
                "--env-name",
                "cdktn-anchor",
                "-l",
                "1",
                "-k",
                "1",
                "--yes",
            ],
            env={},
            tmp_path=tmp_path,
        )

        assert proc.returncode == 0, proc.stderr
        assert "--env-name cdktn-anchor" in proc.stdout
        assert " -l 1" in proc.stdout
        assert " -k 1" in proc.stdout
        assert "--yes" in proc.stdout

    def test_agent_defaults_to_claude_code(self, tmp_path: Path) -> None:
        proc = run_dry([], env={}, tmp_path=tmp_path)

        assert proc.returncode == 0, proc.stderr
        assert " -a claude-code " in proc.stdout

    def test_unrecognized_args_pass_through_verbatim(self, tmp_path: Path) -> None:
        proc = run_dry(
            ["--", "-i", "some-glob-*", "--extra-instruction-path", "./x.md"],
            env={},
            tmp_path=tmp_path,
        )

        assert proc.returncode == 0, proc.stderr
        assert "-i some-glob-*" in proc.stdout
        assert "--extra-instruction-path ./x.md" in proc.stdout


class TestTokenWiringEndToEnd:
    """Confirms the wrapper actually calls into the token-resolution logic
    (not just that the isolated resolve function works) and that the token
    value never appears in the wrapper's own dry-run output."""

    def test_reports_token_unset_with_no_source_available(
        self, tmp_path: Path
    ) -> None:
        proc = run_dry(
            [],
            env={"AWS_BENCH_CLAUDE_TOKEN_FILE": str(tmp_path / "nope")},
            tmp_path=tmp_path,
        )

        assert proc.returncode == 0, proc.stderr
        assert "CLAUDE_CODE_OAUTH_TOKEN_SET=0" in proc.stdout

    def test_reports_token_set_from_file(self, tmp_path: Path) -> None:
        token_file = tmp_path / "tok"
        token_file.write_text("fake-wiring-test-token\n")

        proc = run_dry(
            [],
            env={"AWS_BENCH_CLAUDE_TOKEN_FILE": str(token_file)},
            tmp_path=tmp_path,
        )

        assert proc.returncode == 0, proc.stderr
        assert "CLAUDE_CODE_OAUTH_TOKEN_SET=1" in proc.stdout
        assert "fake-wiring-test-token" not in proc.stdout
        assert "fake-wiring-test-token" not in proc.stderr

    def test_reports_token_set_from_preexisting_env_var(
        self, tmp_path: Path
    ) -> None:
        proc = run_dry(
            [],
            env={
                "AWS_BENCH_CLAUDE_TOKEN_FILE": str(tmp_path / "nope"),
                "CLAUDE_CODE_OAUTH_TOKEN": "fake-preexisting-env-token",
            },
            tmp_path=tmp_path,
        )

        assert proc.returncode == 0, proc.stderr
        assert "CLAUDE_CODE_OAUTH_TOKEN_SET=1" in proc.stdout
        assert "fake-preexisting-env-token" not in proc.stdout
        assert "fake-preexisting-env-token" not in proc.stderr

    def test_dry_run_argv_never_contains_the_token(self, tmp_path: Path) -> None:
        """The token travels as an env var, never as an argv entry — dry-run
        output is argv-only, so it structurally cannot leak the token
        regardless of resolution source. This test pins that invariant."""
        token_file = tmp_path / "tok"
        token_file.write_text("fake-argv-leakage-guard-token\n")

        proc = run_dry(
            ["--scenario-path", "./scenarios", "--path", "./tasks/anchor"],
            env={
                "AWS_BENCH_CLAUDE_TOKEN_FILE": str(token_file),
                "ANTHROPIC_API_KEY": "fake-api-key-also-should-not-leak",
            },
            tmp_path=tmp_path,
        )

        assert proc.returncode == 0, proc.stderr
        assert "fake-argv-leakage-guard-token" not in proc.stdout
        assert "fake-argv-leakage-guard-token" not in proc.stderr
        assert "fake-api-key-also-should-not-leak" not in proc.stdout
        assert "fake-api-key-also-should-not-leak" not in proc.stderr


class TestBudgetWiring:
    """MAX_ITERS/MAX_TOKENS (docs/iac-abstraction-aws-bench-plan.md Phase 2
    item 2 / prereg §4) — exercised entirely via --dry-run, same as every
    other class in this file. budget.json is a real-run-only side effect
    (see run-bench.sh's own comment) so it is deliberately NOT asserted on
    here; only the dry-run-printed values and the injected --ak/--ae argv
    are.
    """

    def test_max_iters_defaults_to_100_and_injects_ak_max_turns(
        self, tmp_path: Path
    ) -> None:
        # Default raised 8 -> 100 (Amendment 22): --max-turns counts agent
        # steps, not feedback cycles, and live scenarios need the headroom.
        proc = run_dry([], env={}, tmp_path=tmp_path)

        assert proc.returncode == 0, proc.stderr
        assert "MAX_ITERS=100" in proc.stdout
        assert "--ak max_turns=100" in proc.stdout

    def test_max_iters_env_var_overrides_default(self, tmp_path: Path) -> None:
        proc = run_dry([], env={"MAX_ITERS": "3"}, tmp_path=tmp_path)

        assert proc.returncode == 0, proc.stderr
        assert "MAX_ITERS=3" in proc.stdout
        assert "--ak max_turns=3" in proc.stdout
        assert "max_turns=100" not in proc.stdout

    def test_max_iters_flag_overrides_env_var(self, tmp_path: Path) -> None:
        proc = run_dry(
            ["--max-iters", "5"], env={"MAX_ITERS": "3"}, tmp_path=tmp_path
        )

        assert proc.returncode == 0, proc.stderr
        assert "MAX_ITERS=5" in proc.stdout
        assert "--ak max_turns=5" in proc.stdout

    def test_max_iters_zero_skips_injection(self, tmp_path: Path) -> None:
        proc = run_dry(["--max-iters", "0"], env={}, tmp_path=tmp_path)

        assert proc.returncode == 0, proc.stderr
        assert "MAX_ITERS=0" in proc.stdout
        assert "max_turns" not in proc.stdout

    def test_max_iters_injected_before_user_override_so_user_wins(
        self, tmp_path: Path
    ) -> None:
        # harbor.cli.utils.parse_kwargs builds its dict by iterating the
        # --ak list in argv order and overwriting on duplicate keys -- the
        # caller's own explicit --ak max_turns=... (passed after `--`) must
        # therefore appear AFTER the script's own injected default in argv.
        proc = run_dry(
            ["--", "--ak", "max_turns=20"], env={}, tmp_path=tmp_path
        )

        assert proc.returncode == 0, proc.stderr
        argv_line = proc.stdout.splitlines()[0]
        assert argv_line.index("max_turns=100") < argv_line.index("max_turns=20")

    def test_max_tokens_unset_by_default(self, tmp_path: Path) -> None:
        proc = run_dry([], env={}, tmp_path=tmp_path)

        assert proc.returncode == 0, proc.stderr
        assert "MAX_TOKENS=\n" in proc.stdout
        assert "CDKTN_BENCH_MAX_TOKENS" not in proc.stdout

    def test_max_tokens_flag_sets_ae_and_dry_run_report(
        self, tmp_path: Path
    ) -> None:
        proc = run_dry(
            ["--max-tokens", "150000"], env={}, tmp_path=tmp_path
        )

        assert proc.returncode == 0, proc.stderr
        assert "MAX_TOKENS=150000" in proc.stdout
        assert "--ae CDKTN_BENCH_MAX_TOKENS=150000" in proc.stdout

    def test_max_tokens_env_var_works_too(self, tmp_path: Path) -> None:
        proc = run_dry([], env={"MAX_TOKENS": "80000"}, tmp_path=tmp_path)

        assert proc.returncode == 0, proc.stderr
        assert "MAX_TOKENS=80000" in proc.stdout
        assert "--ae CDKTN_BENCH_MAX_TOKENS=80000" in proc.stdout


class TestHoldoutEquippingGuard:
    """Runtime CLI counterpart of generator/gen.py::enforce_no_holdout_equipping
    (2026-08-06 fix: "the holdout guard misses ... harbor's real knobs are
    --skill/--mcp-config ... invisible to enforce_no_holdout_equipping").
    Exercised entirely via --dry-run -- the refusal (or lack of one) must
    be decidable before any real trial work happens. Slower than the other
    classes in this file (each case that reaches the guard's `uv run
    python -c` spends real subprocess time resolving specs/split.yaml),
    so run_dry's own 10s timeout is generous enough to absorb it.
    """

    def test_refuses_skill_flag_against_a_holdout_scenario(self, tmp_path: Path) -> None:
        # specs/split.yaml (checked in): sfn-jsonata -> holdout.
        proc = run_dry(
            ["--path", "tasks/anchor/sfn-jsonata-awscdk", "--", "--skill", "./my-skill"],
            env={},
            tmp_path=tmp_path,
        )
        assert proc.returncode == 1
        assert "REFUSED" in proc.stderr
        assert "sfn-jsonata" in proc.stderr
        assert "HOLDOUT" in proc.stderr

    def test_refuses_mcp_config_flag_against_a_holdout_scenario(self, tmp_path: Path) -> None:
        proc = run_dry(
            ["--path", "tasks/anchor/sfn-jsonata-awscdk", "--", "--mcp-config", "./mcp.json"],
            env={},
            tmp_path=tmp_path,
        )
        assert proc.returncode == 1
        assert "REFUSED" in proc.stderr

    def test_allows_skill_flag_against_a_train_scenario(self, tmp_path: Path) -> None:
        # specs/split.yaml (checked in): ecs-swappiness -> train.
        proc = run_dry(
            ["--path", "tasks/anchor/ecs-swappiness-awscdk", "--", "--skill", "./my-skill"],
            env={},
            tmp_path=tmp_path,
        )
        assert proc.returncode == 0, proc.stderr
        assert "--skill ./my-skill" in proc.stdout

    def test_holdout_scenario_with_no_equipping_flags_is_unaffected(
        self, tmp_path: Path
    ) -> None:
        proc = run_dry(
            ["--path", "tasks/anchor/sfn-jsonata-awscdk"], env={}, tmp_path=tmp_path
        )
        assert proc.returncode == 0, proc.stderr

    def test_unclassified_path_does_not_refuse(self, tmp_path: Path) -> None:
        # A path that doesn't resolve to any known spec id at all (no
        # entry in specs/split.yaml) must not be treated as an implicit
        # holdout -- see generator/split.py::spec_group's own "None is
        # 'not yet classified', never an implicit default" contract.
        proc = run_dry(
            ["--path", "tasks/anchor/not-a-real-scenario-awscdk", "--", "--skill", "./s"],
            env={},
            tmp_path=tmp_path,
        )
        assert proc.returncode == 0, proc.stderr

    def test_no_path_and_no_dataset_does_not_crash_on_empty_candidate_array(
        self, tmp_path: Path
    ) -> None:
        # Regression test (2026-08-06 fix round 2): with neither --path nor
        # -d/--dataset supplied, CANDIDATE_SPEC_IDS is legitimately empty
        # (the documented KNOWN LIMITATION above the guard -- this shape
        # cannot be statically narrowed to a scenario from argv alone).
        # Under bash 3.2's `set -u`, expanding "${CANDIDATE_SPEC_IDS[@]}" on
        # a genuinely empty array is an unbound-variable error unless the
        # loop is guarded by an explicit length check first. This must exit
        # 0 (documented can't-narrow-scenario behaviour), not crash with
        # "CANDIDATE_SPEC_IDS[@]: unbound variable".
        proc = run_dry(["--", "--skill", "./s"], env={}, tmp_path=tmp_path)
        assert proc.returncode == 0, proc.stderr
        assert "unbound variable" not in proc.stderr
        assert "--skill ./s" in proc.stdout

    def test_registry_path_with_no_dataset_flag_and_no_path_does_not_crash(
        self, tmp_path: Path
    ) -> None:
        # Same shape via --registry-path (which does not populate DATASET
        # or TASK_PATH) combined with --skill.
        proc = run_dry(
            [
                "--",
                "--registry-path",
                "./local-registry.json",
                "--skill",
                "./s",
            ],
            env={},
            tmp_path=tmp_path,
        )
        assert proc.returncode == 0, proc.stderr
        assert "unbound variable" not in proc.stderr


class TestHelp:
    def test_help_flag_exits_zero_and_does_not_touch_token_resolution(
        self, tmp_path: Path
    ) -> None:
        token_file = tmp_path / "tok"
        token_file.write_text("fake-help-path-token\n")

        base_env = {
            "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
            "HOME": str(tmp_path),
            "AWS_BENCH_CLAUDE_TOKEN_FILE": str(token_file),
        }
        proc = subprocess.run(
            ["bash", str(RUN_BENCH), "--help"],
            cwd=REPO_ROOT,
            env=base_env,
            capture_output=True,
            text=True,
            timeout=10,
        )

        assert proc.returncode == 0, proc.stderr
        assert "Usage: scripts/run-bench.sh" in proc.stdout
        assert "fake-help-path-token" not in proc.stdout
        assert "fake-help-path-token" not in proc.stderr

    def test_usage_advertises_the_default_the_code_actually_uses(
        self, tmp_path: Path
    ) -> None:
        """Doc-drift guard: `--help` said "Default: 8" for a week after
        DECISIONS.md Amendment 22 raised MAX_ITERS 8 -> 100, so an operator
        reading the usage text budgeted for the wrong cap. Ties the advertised
        default to the one `--dry-run` reports, so the two can't drift again.
        """
        help_proc = subprocess.run(
            ["bash", str(RUN_BENCH), "--help"],
            cwd=REPO_ROOT,
            env={"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "HOME": str(tmp_path)},
            capture_output=True,
            text=True,
            timeout=10,
        )
        assert help_proc.returncode == 0, help_proc.stderr

        dry = run_dry([], env={}, tmp_path=tmp_path)
        assert dry.returncode == 0, dry.stderr
        (default,) = [
            line.split("=", 1)[1]
            for line in dry.stdout.splitlines()
            if line.startswith("MAX_ITERS=")
        ]

        assert f"Default: {default}" in help_proc.stdout, (
            f"--help does not advertise the real MAX_ITERS default ({default})"
        )
        assert "Default: 8 (prereg §4)" not in help_proc.stdout


class TestExecTarget:
    """The runner must exec `cdktn-bench`, not `aws-bench`.

    Pinned because the difference is invisible for every task that exists
    today and fatal for the ones that don't: upstream's
    `AwsBenchTrial.create` raises `NotImplementedError("multi-step AWS tasks
    are not yet supported ...")` the moment a task.toml declares `[[steps]]`,
    so a silent revert to `aws-bench` would leave every single-step scenario
    passing and refuse `apigw-redeploy` (the only multi-step scenario)
    outright — at the start of a live, billed run.
    """

    def test_exec_target_is_cdktn_bench(self, tmp_path: Path) -> None:
        proc = run_dry([], env={}, tmp_path=tmp_path)

        assert proc.returncode == 0, proc.stderr
        assert proc.stdout.startswith("uv run cdktn-bench run "), proc.stdout
        assert "uv run aws-bench" not in proc.stdout

    def test_flags_are_unchanged_by_the_flip(self, tmp_path: Path) -> None:
        """cdktn_bench/cli.py registers aws-bench's own `start` function
        object, so flag parity is total by construction -- assert the full
        default argv, not just the binary name."""
        proc = run_dry(["--yes", "-k", "2"], env={}, tmp_path=tmp_path)

        assert proc.returncode == 0, proc.stderr
        argv = proc.stdout.splitlines()[0]
        assert argv == (
            "uv run cdktn-bench run -a claude-code -m claude-sonnet-5 "
            "-o jobs/claude-sonnet-5 -k 2 --yes --ak max_turns=100 "
            f"--ak version={PINNED_CLI_VERSION} "
            "--ae CLAUDE_CODE_DISABLE_BACKGROUND_TASKS=1 "
            "--ae BASH_DEFAULT_TIMEOUT_MS=1800000 --ae BASH_MAX_TIMEOUT_MS=3000000"
        ), argv


class TestForegroundAgentCommands:
    """Every trial disables Claude Code's auto-backgrounding and raises its
    Bash timeouts (DECISIONS.md Amendment 38: print mode kills background
    tasks at turn end, so a backgrounded deploy can never be awaited, and a
    destroy-first replacement legitimately runs past the 120 s default)."""

    def test_disable_background_tasks_and_long_bash_timeouts_are_always_passed(
        self, tmp_path: Path
    ) -> None:
        proc = run_dry([], env={}, tmp_path=tmp_path)

        assert proc.returncode == 0, proc.stderr
        argv = proc.stdout.splitlines()[0]
        assert "--ae CLAUDE_CODE_DISABLE_BACKGROUND_TASKS=1" in argv
        assert "--ae BASH_DEFAULT_TIMEOUT_MS=1800000" in argv
        assert "--ae BASH_MAX_TIMEOUT_MS=3000000" in argv
        # Harbor's own switches are not read by the CLI; passing them would
        # be a silent no-op that looks like the fix.
        assert "FORCE_AUTO_BACKGROUND_TASKS" not in argv
        assert "ENABLE_BACKGROUND_TASKS" not in argv


class TestEffortWiring:
    """--effort/EFFORT -> `--ak reasoning_effort=LEVEL`, which Harbor's
    ClaudeCode agent turns into Claude Code's `--effort LEVEL` (DECISIONS.md
    Amendment 54, effort as a run dimension). Unset must leave the argv every
    pre-effort row was produced with untouched."""

    DEFAULT_ARGV = (
        "uv run cdktn-bench run -a claude-code -m claude-sonnet-5 "
        "-o jobs/claude-sonnet-5 --ak max_turns=100 "
        f"--ak version={PINNED_CLI_VERSION} "
        "--ae CLAUDE_CODE_DISABLE_BACKGROUND_TASKS=1 "
        "--ae BASH_DEFAULT_TIMEOUT_MS=1800000 --ae BASH_MAX_TIMEOUT_MS=3000000"
    )

    def test_unset_effort_leaves_the_argv_unchanged(self, tmp_path: Path) -> None:
        proc = run_dry([], env={}, tmp_path=tmp_path)

        assert proc.returncode == 0, proc.stderr
        assert proc.stdout.splitlines()[0] == self.DEFAULT_ARGV
        assert "EFFORT=default" in proc.stdout.splitlines()

    def test_explicit_default_is_the_same_argv(self, tmp_path: Path) -> None:
        proc = run_dry(["--effort", "default"], env={}, tmp_path=tmp_path)

        assert proc.returncode == 0, proc.stderr
        assert proc.stdout.splitlines()[0] == self.DEFAULT_ARGV

    def test_flag_injects_reasoning_effort(self, tmp_path: Path) -> None:
        proc = run_dry(["--effort", "high"], env={}, tmp_path=tmp_path)

        assert proc.returncode == 0, proc.stderr
        argv = proc.stdout.splitlines()[0]
        assert "--ak reasoning_effort=high" in argv
        assert "EFFORT=high" in proc.stdout.splitlines()

    def test_env_var_works_and_flag_wins(self, tmp_path: Path) -> None:
        proc = run_dry([], env={"EFFORT": "low"}, tmp_path=tmp_path)
        assert "--ak reasoning_effort=low" in proc.stdout

        proc = run_dry(["--effort", "max"], env={"EFFORT": "low"}, tmp_path=tmp_path)
        assert "--ak reasoning_effort=max" in proc.stdout
        assert "reasoning_effort=low" not in proc.stdout

    def test_every_level_harbor_declares_is_accepted(self, tmp_path: Path) -> None:
        from harbor.agents.installed.claude_code import ClaudeCode

        (flag,) = [f for f in ClaudeCode.CLI_FLAGS if f.kwarg == "reasoning_effort"]
        for level in flag.choices:
            proc = run_dry(["--effort", level], env={}, tmp_path=tmp_path)
            assert proc.returncode == 0, proc.stderr
            assert f"--ak reasoning_effort={level}" in proc.stdout

    def test_unknown_level_is_refused(self, tmp_path: Path) -> None:
        proc = run_dry(["--effort", "turbo"], env={}, tmp_path=tmp_path)

        assert proc.returncode == 2
        assert "turbo" in proc.stderr
        assert proc.stdout == ""

    def test_host_effort_env_var_is_refused(self, tmp_path: Path) -> None:
        # Harbor's env_fallback would put it on the launch line unrecorded.
        proc = run_dry([], env={"CLAUDE_CODE_EFFORT_LEVEL": "high"}, tmp_path=tmp_path)

        assert proc.returncode == 2
        assert "CLAUDE_CODE_EFFORT_LEVEL" in proc.stderr

    def test_passthrough_effort_is_refused(self, tmp_path: Path) -> None:
        for extra in (
            ["--", "--ak", "reasoning_effort=low"],
            ["--agent-kwarg", "reasoning_effort=low"],
            ["--ae", "CLAUDE_CODE_EFFORT_LEVEL=low"],
            ["--", "--agent-env=CLAUDE_CODE_EFFORT_LEVEL=low"],
        ):
            proc = run_dry(extra, env={}, tmp_path=tmp_path)
            assert proc.returncode == 2, extra
            assert "--effort" in proc.stderr


class TestClaudeCodeVersionPin:
    """The Claude Code CLI is pinned by default (DECISIONS.md Amendment 57):
    `--ak version=<pin>` from scripts/claude-code.version, overridable only by
    --claude-code-version / CDKTN_CLAUDE_CODE_VERSION, never by passthrough."""

    def test_pin_file_is_the_default(self, tmp_path: Path) -> None:
        proc = run_dry([], env={}, tmp_path=tmp_path)

        assert proc.returncode == 0, proc.stderr
        assert f"--ak version={PINNED_CLI_VERSION}" in proc.stdout.splitlines()[0]
        assert f"CLAUDE_CODE_VERSION={PINNED_CLI_VERSION}" in proc.stdout.splitlines()

    def test_pin_is_the_one_npm_release_checked_in(self) -> None:
        assert PINNED_CLI_VERSION == "2.1.337"

    def test_flag_and_env_override_and_flag_wins(self, tmp_path: Path) -> None:
        proc = run_dry([], env={"CDKTN_CLAUDE_CODE_VERSION": "2.1.300"}, tmp_path=tmp_path)
        assert "--ak version=2.1.300" in proc.stdout
        assert f"version={PINNED_CLI_VERSION}" not in proc.stdout

        proc = run_dry(
            ["--claude-code-version", "2.1.320"],
            env={"CDKTN_CLAUDE_CODE_VERSION": "2.1.300"},
            tmp_path=tmp_path,
        )
        assert "--ak version=2.1.320" in proc.stdout
        assert "version=2.1.300" not in proc.stdout

    def test_non_release_is_refused(self, tmp_path: Path) -> None:
        for bad in ("latest", "stable", "2.1", "2.1.337 ", "2.1.x", "v2.1.337"):
            proc = run_dry(["--claude-code-version", bad], env={}, tmp_path=tmp_path)
            assert proc.returncode == 2, bad
            assert "exact X.Y.Z" in proc.stderr
            assert proc.stdout == ""

    def test_passthrough_version_is_refused(self, tmp_path: Path) -> None:
        for extra in (
            ["--", "--ak", "version=2.1.1"],
            ["--agent-kwarg", "version=2.1.1"],
            ["--", "--ak=version=2.1.1"],
            ["--agent-kwarg=version=2.1.1"],
        ):
            proc = run_dry(extra, env={}, tmp_path=tmp_path)
            assert proc.returncode == 2, extra
            assert "--claude-code-version" in proc.stderr

    def test_other_agents_get_no_version(self, tmp_path: Path) -> None:
        proc = run_dry(["-a", "oracle"], env={}, tmp_path=tmp_path)

        assert proc.returncode == 0, proc.stderr
        assert "version=" not in proc.stdout.splitlines()[0]

    def test_harbor_turns_the_kwarg_into_the_install(self) -> None:
        import inspect

        from harbor.agents.installed.claude_code import ClaudeCode

        source = inspect.getsource(ClaudeCode.install)
        assert "@anthropic-ai/claude-code{'@' + self._version" in source
        assert "install.sh | bash -s --{version_flag}" in source


class TestTunedFormsAreOutOfTheBattery:
    """The battery enumerates the empty-equipping cells only: a dataset or
    directory run excludes every `*-tuned`/`*-tuned-stale`/`*-pointer` task by rule, and a
    `--path` naming one is refused, unless --include-tuned asks for them
    (DECISIONS.md Amendment 65). The tasks stay generated and gated."""

    EXCLUDES = "-x *-tuned -x *-tuned-stale -x *-pointer"

    def test_dataset_run_excludes_tuned_tasks(self, tmp_path: Path) -> None:
        proc = run_dry(
            ["--registry-path", "./local-registry.json", "-d", "cdktn-bench-anchor@0.1.0"],
            env={},
            tmp_path=tmp_path,
        )
        assert proc.returncode == 0, proc.stderr
        assert self.EXCLUDES in proc.stdout.splitlines()[0]

    def test_directory_run_excludes_tuned_tasks(self, tmp_path: Path) -> None:
        proc = run_dry(["--path", "./tasks/anchor"], env={}, tmp_path=tmp_path)
        assert proc.returncode == 0, proc.stderr
        assert self.EXCLUDES in proc.stdout.splitlines()[0]

    def test_path_naming_a_tuned_task_is_refused(self, tmp_path: Path) -> None:
        for suffix in ("tuned", "tuned-stale", "pointer"):
            proc = run_dry(
                ["--path", f"./tasks/anchor/s3-bucket-hardening-decomposition-awscdk-{suffix}/"],
                env={},
                tmp_path=tmp_path,
            )
            assert proc.returncode == 2, proc.stdout
            assert "tuned form" in proc.stderr

    def test_include_tuned_lifts_both(self, tmp_path: Path) -> None:
        for args, env in (
            (["--include-tuned"], {}),
            ([], {"CDKTN_INCLUDE_TUNED": "1"}),
        ):
            proc = run_dry(
                [*args, "--path", "./tasks/anchor/s3-bucket-hardening-decomposition-awscdk-tuned"],
                env=env,
                tmp_path=tmp_path,
            )
            assert proc.returncode == 0, proc.stderr
            assert "-x " not in proc.stdout.splitlines()[0]

    def test_every_tuned_task_in_the_registry_matches_an_exclude(self) -> None:
        import fnmatch
        import json

        datasets = json.loads((REPO_ROOT / "local-registry.json").read_text())
        names = [t["name"] for d in datasets for t in d["tasks"]]
        tuned = [n for n in names if n.endswith(("-tuned", "-tuned-stale", "-pointer"))]
        assert tuned, "the registry is expected to carry the tuned forms"
        patterns = self.EXCLUDES.replace("-x ", "").split()
        assert all(any(fnmatch.fnmatch(n, p) for p in patterns) for n in tuned)
        assert not [n for n in names if n not in tuned and any(fnmatch.fnmatch(n, p) for p in patterns)]


PREBUILD_SCENARIOS = REPO_ROOT / "scripts" / "prebuild-scenarios.sh"


def _fake_docker(bin_dir: Path, *, fail: bool) -> Path:
    """A `docker` that records its argv and either succeeds or fails the way an
    arm64 host without amd64 emulation does."""
    bin_dir.mkdir(parents=True, exist_ok=True)
    log = bin_dir / "docker.log"
    failure = 'echo "exec /bin/sh: exec format error" >&2; exit 1' if fail else "exit 0"
    (bin_dir / "docker").write_text(
        f'#!/usr/bin/env bash\nprintf "%s\\n" "$*" >> "{log}"\n{failure}\n'
    )
    (bin_dir / "docker").chmod(0o755)
    return log


def _scenario_dir(root: Path, dirname: str, name: str) -> Path:
    d = root / dirname
    (d / "scenario").mkdir(parents=True)
    (d / "scenario.toml").write_text(f'schema_version = "1.0"\n\n[scenario]\nname = "{name}"\n')
    (d / "scenario" / "Dockerfile").write_text("FROM --platform=linux/amd64 scratch\n")
    return d


class TestScenarioImagePreflight:
    """aws-bench's post-trial reset builds `awsbench-<scenario>` on the run host
    the first time it runs, after the first trial; a host that cannot build it
    voids every mutating trial. run-bench.sh builds every scenario the run can
    use before the first trial and refuses the run when one fails."""

    def test_scenario_path_run_lists_its_children(self, tmp_path: Path) -> None:
        proc = run_dry(["--scenario-path", "./scenarios"], env={}, tmp_path=tmp_path)
        assert proc.returncode == 0, proc.stderr
        listed = proc.stdout.splitlines()[-1].removeprefix("SCENARIO_PREFLIGHT=").split()
        assert sorted(listed) == sorted(
            f"./scenarios/{p.name}" for p in (REPO_ROOT / "scenarios").iterdir()
            if (p / "scenario" / "Dockerfile").is_file()
        )

    def test_registry_run_lists_the_datasets_scenarios(self, tmp_path: Path) -> None:
        import json

        proc = run_dry(
            ["--registry-path", "./local-registry.json", "-d", "cdktn-bench-anchor@0.1.0"],
            env={},
            tmp_path=tmp_path,
        )
        assert proc.returncode == 0, proc.stderr
        datasets = json.loads((REPO_ROOT / "local-registry.json").read_text())
        expected = [
            s["path"] for d in datasets if d["name"] == "cdktn-bench-anchor" for s in d["scenarios"]
        ]
        assert expected
        assert proc.stdout.splitlines()[-1] == "SCENARIO_PREFLIGHT=" + " ".join(expected)

    def test_opt_out_lists_nothing(self, tmp_path: Path) -> None:
        for args, env in (
            (["--no-scenario-preflight"], {}),
            ([], {"CDKTN_SCENARIO_PREFLIGHT": "0"}),
        ):
            proc = run_dry(args, env=env, tmp_path=tmp_path)
            assert proc.returncode == 0, proc.stderr
            assert proc.stdout.splitlines()[-1] == "SCENARIO_PREFLIGHT="

    def test_builds_with_the_resets_command_and_tag(self, tmp_path: Path) -> None:
        log = _fake_docker(tmp_path / "bin", fail=False)
        scen = _scenario_dir(tmp_path, "shard-dir", "Anchor-9")
        proc = subprocess.run(
            ["bash", str(PREBUILD_SCENARIOS), str(scen)],
            env={**os.environ, "PATH": f"{tmp_path / 'bin'}{os.pathsep}{os.environ['PATH']}"},
            capture_output=True,
            text=True,
            timeout=10,
        )
        assert proc.returncode == 0, proc.stderr
        assert log.read_text().splitlines() == [
            f"build --rm --force-rm --pull=false -t awsbench-anchor-9 {scen}/scenario"
        ]

    def test_a_failed_build_refuses_the_run_before_any_trial(self, tmp_path: Path) -> None:
        log = _fake_docker(tmp_path / "bin", fail=True)
        uv_log = tmp_path / "bin" / "uv.log"
        (tmp_path / "bin" / "uv").write_text(f'#!/usr/bin/env bash\necho "$*" >> "{uv_log}"\n')
        (tmp_path / "bin" / "uv").chmod(0o755)
        scenarios = tmp_path / "scenarios"
        _scenario_dir(scenarios, "anchor-1", "anchor-1")
        _scenario_dir(scenarios, "anchor-2", "anchor-2")
        jobs = tmp_path / "jobs"
        proc = subprocess.run(
            ["bash", str(RUN_BENCH), "--scenario-path", str(scenarios), "-o", str(jobs)],
            cwd=REPO_ROOT,
            env={
                "PATH": f"{tmp_path / 'bin'}{os.pathsep}{os.environ.get('PATH', '/usr/bin:/bin')}",
                "HOME": str(tmp_path),
                "CLAUDE_CODE_OAUTH_TOKEN": "unused",
            },
            capture_output=True,
            text=True,
            timeout=20,
        )
        assert proc.returncode == 1, proc.stdout + proc.stderr
        # Every scenario is attempted, so the refusal names all of them.
        assert len(log.read_text().splitlines()) == 2
        assert "REFUSED: 2 scenario image(s) did not build" in proc.stderr
        assert "exec format error" in proc.stderr
        # Refused before the runner, the asset mirror or budget.json.
        assert not uv_log.exists()
        assert not jobs.exists()


def test_a_bridge_run_without_its_packages_is_refused_before_the_runner(tmp_path: Path) -> None:
    """The whole runner argv reaches the staging step, and its refusal ends the run."""
    uv_log = tmp_path / "bin" / "uv.log"
    uv_log.parent.mkdir()
    fake_uv = tmp_path / "bin" / "uv"
    fake_uv.write_text(f'#!/usr/bin/env bash\necho "$*" >> "{uv_log}"\nexit 1\n')
    fake_uv.chmod(0o755)
    proc = subprocess.run(
        ["bash", str(RUN_BENCH), "--no-scenario-preflight", "--path", "tasks/anchor",
         "-o", str(tmp_path / "jobs"), "--include-task-name", "*bridge*"],
        cwd=REPO_ROOT,
        env={
            "PATH": f"{tmp_path / 'bin'}{os.pathsep}{os.environ.get('PATH', '/usr/bin:/bin')}",
            "HOME": str(tmp_path),
            "CLAUDE_CODE_OAUTH_TOKEN": "unused",
        },
        capture_output=True,
        text=True,
        timeout=20,
    )
    assert proc.returncode == 1, proc.stdout + proc.stderr
    calls = uv_log.read_text().splitlines()
    assert len(calls) == 1
    assert calls[0].startswith("run python scripts/bridge_tarballs.py stage --for-run run -a claude-code ")
    assert "--path tasks/anchor" in calls[0] and calls[0].endswith("--include-task-name *bridge*")


class TestModelEndpoint:
    """--model-endpoint points the same harness at an Anthropic-compatible
    endpoint (DECISIONS.md Amendment 74, the local-model comparison). The URL
    and token reach the runner through its environment only, and no Claude
    credential travels with them."""

    URL = "https://models.example.invalid/v1"
    TOKEN = "fake-endpoint-bearer-token"
    MODEL = "fam-35b:q8-5x200k"
    LABEL = "server-1.2.3/fam-35b/q8/5x204800"
    FLAGS = ["--model-endpoint", URL, "-m", MODEL, "--context-limit", "204800", "--endpoint-label", LABEL]

    def _run(self, tmp_path: Path, args: list[str] | None = None, **env: str):
        return run_dry(
            self.FLAGS if args is None else args,
            env={"CDKTN_MODEL_ENDPOINT_TOKEN": self.TOKEN, **env},
            tmp_path=tmp_path,
        )

    def test_argv_carries_the_settings_and_neither_url_nor_token(self, tmp_path: Path) -> None:
        proc = self._run(tmp_path)

        assert proc.returncode == 0, proc.stderr
        assert proc.stdout.splitlines()[0] == (
            f"uv run cdktn-bench run -a claude-code -m {self.MODEL} "
            "-o jobs/fam-35b-q8-5x200k --ak max_turns=100 "
            f"--ak version={PINNED_CLI_VERSION} "
            "--ae CLAUDE_CODE_DISABLE_BACKGROUND_TASKS=1 "
            "--ae BASH_DEFAULT_TIMEOUT_MS=1800000 --ae BASH_MAX_TIMEOUT_MS=3000000 "
            "--ae ANTHROPIC_AUTH_TOKEN=${ANTHROPIC_AUTH_TOKEN} "
            f"--ae ANTHROPIC_SMALL_FAST_MODEL={self.MODEL} "
            "--ae CLAUDE_CODE_MAX_CONTEXT_TOKENS=204800 "
            "--ae CLAUDE_CODE_ATTRIBUTION_HEADER=0 "
            f"--ae CDKTN_BENCH_ENDPOINT_LABEL={self.LABEL} "
            "--ae CDKTN_BENCH_CONTEXT_LIMIT=204800"
        )
        for secret in (self.TOKEN, self.URL, "models.example.invalid"):
            assert secret not in proc.stdout
            assert secret not in proc.stderr
        assert "MODEL_ENDPOINT=<redacted>" in proc.stdout
        assert "MODEL_ENDPOINT_TOKEN=<redacted>" in proc.stdout

    def test_env_vars_are_equivalent_to_the_flags(self, tmp_path: Path) -> None:
        by_flag = self._run(tmp_path)
        by_env = self._run(
            tmp_path,
            ["-m", self.MODEL],
            CDKTN_MODEL_ENDPOINT=self.URL,
            CDKTN_MODEL_CONTEXT_LIMIT="204800",
            CDKTN_MODEL_ENDPOINT_LABEL=self.LABEL,
        )

        assert by_env.returncode == 0, by_env.stderr
        assert by_env.stdout == by_flag.stdout

    def test_a_claude_credential_in_the_shell_is_not_forwarded(self, tmp_path: Path) -> None:
        token_file = tmp_path / "tok"
        token_file.write_text("fake-claude-file-token\n")
        proc = self._run(
            tmp_path,
            CLAUDE_CODE_OAUTH_TOKEN="fake-claude-oauth-token",
            ANTHROPIC_API_KEY="fake-anthropic-api-key",
            AWS_BENCH_CLAUDE_TOKEN_FILE=str(token_file),
        )

        assert proc.returncode == 0, proc.stderr
        assert "CLAUDE_CODE_OAUTH_TOKEN_SET=0" in proc.stdout
        assert "no Claude credential resolved" not in proc.stderr
        for secret in ("fake-claude-oauth-token", "fake-anthropic-api-key", "fake-claude-file-token"):
            assert secret not in proc.stdout + proc.stderr

    def test_the_runner_environment_holds_only_the_endpoint_credential(self, tmp_path: Path) -> None:
        """What Harbor reads from the runner's environment, observed through a
        stand-in `uv` on a real (non-dry) run that stops at the first `uv` call."""
        fake_bin = tmp_path / "bin"
        fake_bin.mkdir()
        seen = tmp_path / "seen.txt"
        (fake_bin / "uv").write_text(
            "#!/bin/sh\n"
            f'{{ echo "base=${{ANTHROPIC_BASE_URL-}}"; echo "auth=${{ANTHROPIC_AUTH_TOKEN-}}";'
            f' echo "oauth=${{CLAUDE_CODE_OAUTH_TOKEN-}}"; echo "key=${{ANTHROPIC_API_KEY-}}"; }} > {seen}\n'
            "exit 1\n"
        )
        (fake_bin / "uv").chmod(0o755)
        proc = subprocess.run(
            ["bash", str(RUN_BENCH), *self.FLAGS, "--no-scenario-preflight", "-o", str(tmp_path / "jobs")],
            cwd=REPO_ROOT,
            env={
                "PATH": f"{fake_bin}:/usr/bin:/bin",
                "HOME": str(tmp_path),
                "CDKTN_MODEL_ENDPOINT_TOKEN": self.TOKEN,
                "CLAUDE_CODE_OAUTH_TOKEN": "fake-claude-oauth-token",
                "ANTHROPIC_API_KEY": "fake-anthropic-api-key",
            },
            capture_output=True,
            text=True,
            timeout=10,
        )

        assert proc.returncode == 1, proc.stderr
        assert seen.read_text().splitlines() == [f"base={self.URL}", f"auth={self.TOKEN}", "oauth=", "key="]
        assert self.TOKEN not in proc.stdout + proc.stderr
        assert self.TOKEN not in (tmp_path / "jobs" / "budget.json").read_text()

    def test_missing_token_limit_or_label_is_refused(self, tmp_path: Path) -> None:
        no_token = run_dry(self.FLAGS, env={}, tmp_path=tmp_path)
        assert no_token.returncode == 2
        assert "CDKTN_MODEL_ENDPOINT_TOKEN" in no_token.stderr

        no_limit = self._run(tmp_path, ["--model-endpoint", self.URL, "-m", self.MODEL, "--endpoint-label", self.LABEL])
        assert no_limit.returncode == 2
        assert "--context-limit" in no_limit.stderr and "no default" in no_limit.stderr

        no_label = self._run(tmp_path, ["--model-endpoint", self.URL, "-m", self.MODEL, "--context-limit", "204800"])
        assert no_label.returncode == 2
        assert "--endpoint-label" in no_label.stderr

    def test_a_label_naming_the_host_or_a_plain_http_url_is_refused(self, tmp_path: Path) -> None:
        host_label = self._run(tmp_path, [*self.FLAGS, "--endpoint-label", "models.example.invalid/q8"])
        assert host_label.returncode == 2
        assert "must not name the endpoint's host" in host_label.stderr

        http = self._run(tmp_path, [*self.FLAGS, "--model-endpoint", "http://models.example.invalid"])
        assert http.returncode == 2
        assert "https://" in http.stderr

    def test_the_served_model_must_be_named(self, tmp_path: Path) -> None:
        """The default is a Claude model id, which would be requested from the
        endpoint and filed under the first-party jobs dir."""
        without = [a for a in self.FLAGS if a not in ("-m", self.MODEL)]
        missing = self._run(tmp_path, without)
        assert missing.returncode == 2
        assert "needs -m" in missing.stderr
        assert "claude-sonnet-5" not in missing.stdout

        by_env = self._run(tmp_path, without, MODEL=self.MODEL)
        assert by_env.returncode == 0, by_env.stderr
        assert by_env.stdout == self._run(tmp_path).stdout

    def test_the_label_check_ignores_case_and_refuses_url_credentials(self, tmp_path: Path) -> None:
        upper_url = self._run(
            tmp_path,
            [*self.FLAGS, "--model-endpoint", "https://Models.Example.INVALID:8443/v1",
             "--endpoint-label", "srv/models.example.invalid/q8"],
        )
        assert upper_url.returncode == 2
        assert "must not name the endpoint's host" in upper_url.stderr

        upper_label = self._run(tmp_path, [*self.FLAGS, "--endpoint-label", "srv/MODELS.example.invalid/q8"])
        assert upper_label.returncode == 2
        assert "must not name the endpoint's host" in upper_label.stderr

        userinfo = self._run(
            tmp_path,
            [*self.FLAGS, "--model-endpoint", "https://user:fake-pass@models.example.invalid/v1"],
        )
        assert userinfo.returncode == 2
        assert "must not carry credentials" in userinfo.stderr
        assert "fake-pass" not in userinfo.stdout + userinfo.stderr

        no_host = self._run(tmp_path, [*self.FLAGS, "--model-endpoint", "https://:8443/v1"])
        assert no_host.returncode == 2
        assert "names no host" in no_host.stderr

    def test_no_credential_or_model_role_can_be_passed_through(self, tmp_path: Path) -> None:
        """Harbor applies a pass-through --ae after the wrapper's own, so each
        of these would undo the mode."""
        for assignment in (
            "ANTHROPIC_API_KEY=fake-anthropic-api-key",
            "CLAUDE_CODE_OAUTH_TOKEN=fake-claude-oauth-token",
            "ANTHROPIC_MODEL=claude-sonnet-5",
            "ANTHROPIC_DEFAULT_HAIKU_MODEL=claude-haiku-4-5",
            "ANTHROPIC_SMALL_FAST_MODEL=claude-haiku-4-5",
            "CLAUDE_CODE_SUBAGENT_MODEL=claude-sonnet-5",
            "CLAUDE_CODE_USE_BEDROCK=1",
            "CLAUDE_CODE_ATTRIBUTION_HEADER=1",
        ):
            for extra in (["--ae", assignment], [f"--agent-env={assignment}"]):
                proc = self._run(tmp_path, [*self.FLAGS, "--", *extra])
                assert proc.returncode == 2, (extra, proc.stdout)
                assert "cannot be passed through" in proc.stderr
                assert assignment.split("=", 1)[1] not in proc.stdout + proc.stderr

        unrelated = self._run(tmp_path, [*self.FLAGS, "--", "--ae", "MY_FLAG=1"])
        assert unrelated.returncode == 0, unrelated.stderr
        assert unrelated.stdout.splitlines()[0].endswith("--ae MY_FLAG=1")

    def test_a_shell_trace_prints_neither_url_nor_token(self, tmp_path: Path) -> None:
        def traced(args: list[str], **env: str) -> subprocess.CompletedProcess[str]:
            return subprocess.run(
                ["bash", "-x", str(RUN_BENCH), "--dry-run", *args],
                cwd=REPO_ROOT,
                env={
                    "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
                    "HOME": str(tmp_path),
                    "MISE_TRUSTED_CONFIG_PATHS": str(Path.home()),
                    **env,
                },
                capture_output=True,
                text=True,
                timeout=10,
            )

        by_flag = traced(self.FLAGS, CDKTN_MODEL_ENDPOINT_TOKEN=self.TOKEN)
        by_env = traced(
            [a for a in self.FLAGS if a not in ("--model-endpoint", self.URL)],
            CDKTN_MODEL_ENDPOINT_TOKEN=self.TOKEN,
            CDKTN_MODEL_ENDPOINT=self.URL,
        )
        refused = traced([*self.FLAGS, "--endpoint-label", "models.example.invalid"], CDKTN_MODEL_ENDPOINT_TOKEN=self.TOKEN)
        for proc, rc in ((by_flag, 0), (by_env, 0), (refused, 2)):
            assert proc.returncode == rc, proc.stderr
            for secret in (self.TOKEN, self.URL, "models.example.invalid"):
                assert secret not in proc.stdout + proc.stderr
            assert "shell tracing is off" in proc.stderr

        first_party = traced([], CDKTN_MODEL_ENDPOINT_TOKEN=self.TOKEN)
        assert first_party.returncode == 0
        assert "+ ARGS+=(" in first_party.stderr
        assert self.TOKEN not in first_party.stderr

    def test_endpoint_variables_cannot_be_passed_through(self, tmp_path: Path) -> None:
        for assignment in (
            "ANTHROPIC_BASE_URL=https://elsewhere.invalid",
            "CDKTN_BENCH_ENDPOINT_LABEL=forged",
            "CLAUDE_CODE_MAX_CONTEXT_TOKENS=1",
        ):
            for extra in (["--ae", assignment], [f"--ae={assignment}"]):
                proc = run_dry(["--", *extra], env={}, tmp_path=tmp_path)
                assert proc.returncode == 2, (extra, proc.stdout)
                assert "cannot be passed through" in proc.stderr

    def test_bedrock_mode_or_another_agent_is_refused(self, tmp_path: Path) -> None:
        bedrock = self._run(tmp_path, CLAUDE_CODE_USE_BEDROCK="1")
        assert bedrock.returncode == 2
        assert "BEDROCK" in bedrock.stderr

        other = self._run(tmp_path, [*self.FLAGS, "-a", "oracle"])
        assert other.returncode == 2
        assert "claude-code agent only" in other.stderr


class TestWithoutModelEndpoint:
    """Off by default: endpoint settings that are present without the endpoint
    change nothing or refuse, and never reach the argv."""

    def test_a_leftover_endpoint_token_changes_nothing(self, tmp_path: Path) -> None:
        plain = run_dry([], env={}, tmp_path=tmp_path)
        with_token = run_dry([], env={"CDKTN_MODEL_ENDPOINT_TOKEN": "fake-leftover-token"}, tmp_path=tmp_path)

        assert plain.returncode == 0, plain.stderr
        assert plain.stdout.splitlines()[0] == TestEffortWiring.DEFAULT_ARGV
        assert with_token.stdout == plain.stdout
        assert with_token.stderr == plain.stderr
        assert "MODEL_ENDPOINT" not in plain.stdout

    def test_limit_or_label_without_an_endpoint_is_refused(self, tmp_path: Path) -> None:
        for args in (["--context-limit", "204800"], ["--endpoint-label", "server/model"]):
            proc = run_dry(args, env={}, tmp_path=tmp_path)
            assert proc.returncode == 2
            assert "only with --model-endpoint" in proc.stderr

    def test_model_role_pass_through_is_still_accepted(self, tmp_path: Path) -> None:
        proc = run_dry(["--", "--ae", "ANTHROPIC_SMALL_FAST_MODEL=claude-haiku-4-5"], env={}, tmp_path=tmp_path)

        assert proc.returncode == 0, proc.stderr
        assert proc.stdout.splitlines()[0] == (
            TestEffortWiring.DEFAULT_ARGV + " --ae ANTHROPIC_SMALL_FAST_MODEL=claude-haiku-4-5"
        )

    def test_a_host_base_url_without_the_flag_is_refused(self, tmp_path: Path) -> None:
        proc = run_dry([], env={"ANTHROPIC_BASE_URL": "https://elsewhere.invalid"}, tmp_path=tmp_path)

        assert proc.returncode == 2
        assert "--model-endpoint" in proc.stderr
        assert "elsewhere.invalid" not in proc.stdout + proc.stderr
