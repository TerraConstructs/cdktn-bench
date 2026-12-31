"""Gate 3 (gates/emit_result.py) proven against the synthetic per-arm fixtures.

Each arm contributes three trial-dir fixtures:

- genuine/       toolchain invoked, no infra signal      -> validity_class="valid", score emitted
- bypass/        toolchain never invoked, no infra signal -> validity_class="invalid-bypass", refused
- infra-failure/ an infra-failure log signal is present   -> validity_class="invalid-infra", refused
                 (regardless of what the trajectory itself would otherwise
                 audit to — infra takes priority, proven below)
"""

from __future__ import annotations

import json
import shutil
import sys
from pathlib import Path

import pytest

from gates.emit_result import (
    _extract_score_fields,
    _INFRA_SIGNS,
    BROWNFIELD,
    CliVersionUndeterminable,
    DEFAULT_EFFORT,
    EFFORT_ENV,
    EFFORT_LEVELS,
    EffortUndeterminable,
    GREENFIELD,
    INVALID_BYPASS,
    INVALID_INFRA,
    MULTI_STEP,
    MULTI_STEP_BROWNFIELD,
    PRE_CONFIGURED_ACCOUNT,
    PRE_CONFIGURED_ACCOUNT_BROWNFIELD,
    RUNNER_RECORD_NAME,
    RunnerUndeterminable,
    ScenarioFormUndeterminable,
    VALID,
    build_result_record,
    classify_infra_failure,
    extract_n_llm_calls,
    read_budget,
    read_cli_version,
    read_effort,
    read_runner,
    read_tier1_not_verifiable,
    derive_scenario_form,
    read_tier_evidence,
    resolve_split_group,
    to_result_row,
)
from gates.tests.conftest import ARMS, FIXTURES_DIR, REPO_ROOT, SCENARIOS, trial_dir
from metrics.validate_result import validate_result
from oracles.tests.toolcheck import find_tool

# @sha256: short-circuits compute_equipping_hash's docker-inspect fallback
# path (gates/equipping.py `_resolve_image_digest`) so these tests never
# shell out to docker and stay fast/deterministic without a daemon.
FAKE_DIGEST_IMAGE_REF = "cdktn-bench/fixture@sha256:" + "0" * 64


@pytest.mark.parametrize("arm", ARMS)
def test_genuine_use_is_valid_and_emits_score(arm: str, task_dir) -> None:
    record = build_result_record(
        trial_dir(arm, "genuine"),
        arm,
        task_dir,
        FAKE_DIGEST_IMAGE_REF,
        {"model": "claude-sonnet-5"},
    )
    assert record["validity_class"] == VALID
    assert record["valid"] is True
    assert record["score_emitted"] is True
    assert record["audit"]["valid"] is True
    assert record["infra"] is None
    assert record["reward"] == 1.0
    assert record["cost_usd"] is not None
    assert record["equipping_hash"] is not None
    assert len(record["equipping_hash"]) == 64
    int(record["equipping_hash"], 16)  # must be valid hex


@pytest.mark.parametrize("arm", ARMS)
def test_bypass_is_refused(arm: str, task_dir) -> None:
    record = build_result_record(
        trial_dir(arm, "bypass"),
        arm,
        task_dir,
        FAKE_DIGEST_IMAGE_REF,
        {"model": "claude-sonnet-5"},
    )
    assert record["validity_class"] == INVALID_BYPASS
    assert record["valid"] is False
    assert record["score_emitted"] is False
    assert "reward" not in record, "an invalid trial must never carry a score/reward field"
    assert record["audit"]["valid"] is False
    assert record["infra"] is None
    # Still gets an equipping hash: even a refused row is traceable to its equipping.
    assert record["equipping_hash"] is not None


@pytest.mark.parametrize("arm", ARMS)
def test_infra_failure_is_refused_and_takes_priority_over_bypass(arm: str, task_dir) -> None:
    d = trial_dir(arm, "infra-failure")
    # Sanity: the audit gate alone, run on this same trajectory, would also
    # say invalid (no toolchain evidence) -- proving emit_result's
    # invalid-infra verdict isn't just re-deriving invalid-bypass by luck.
    infra = classify_infra_failure(d)
    assert infra is not None, "fixture must contain a detectable infra-failure signal"

    record = build_result_record(d, arm, task_dir, FAKE_DIGEST_IMAGE_REF, {})
    assert record["validity_class"] == INVALID_INFRA
    assert record["valid"] is False
    assert record["score_emitted"] is False
    assert "reward" not in record
    assert record["infra"]["kind"] == infra["kind"]


def test_infra_kinds_are_distinct_across_arm_fixtures() -> None:
    """The infra-failure fixtures were deliberately authored so that every kind
    in the classifier's pattern table (oom / docker-daemon / env-auth) is
    exercised, not just its first entry. The table has three kinds and the bench
    has more arms than that, so hcl-modules and bridge repeat hcl-raw's kind."""
    kinds = {arm: classify_infra_failure(trial_dir(arm, "infra-failure"))["kind"] for arm in ARMS}
    assert kinds == {
        "awscdk": "docker-daemon",
        "hcl-raw": "env-auth",
        "terraconstructs": "oom",
        "hcl-modules": "env-auth",
        "bridge": "env-auth",
    }
    assert set(kinds.values()) == {kind for kind, _ in _INFRA_SIGNS}


def test_classify_infra_failure_returns_none_for_clean_trial(task_dir) -> None:
    assert classify_infra_failure(trial_dir("awscdk", "genuine")) is None
    assert classify_infra_failure(trial_dir("awscdk", "bypass")) is None


def test_agent_authored_output_cannot_self_void_a_genuine_trial(task_dir) -> None:
    """Regression test for the "self-void / censoring vector" finding: an
    infra-failure phrase written into the AGENT's own output file
    (agent/agent-output.txt) must never flip a genuine trial to
    invalid-infra -- only harness-owned logs (trial.log/exception.txt/
    result.json) may drive that classification."""
    import shutil

    src = trial_dir("awscdk", "genuine")
    tmp = Path(__file__).resolve().parent / "fixtures" / "awscdk" / "_tmp-self-void-proof"
    if tmp.exists():
        shutil.rmtree(tmp)
    shutil.copytree(src, tmp)
    try:
        (tmp / "agent" / "agent-output.txt").write_text(
            "Note: the build was slow, probably out of memory pressure.\n"
        )
        (tmp / "agent" / "claude-code.txt").write_text(
            "authentication_error: invalid api key, just mentioning it in passing\n"
        )
        record = build_result_record(tmp, "awscdk", task_dir, FAKE_DIGEST_IMAGE_REF, {"model": "claude-sonnet-5"})
        assert record["validity_class"] == VALID, (
            "an infra-failure phrase in agent-authored output must not void a genuine trial"
        )
        assert record["score_emitted"] is True
        assert record["reward"] == 1.0
    finally:
        shutil.rmtree(tmp)


def test_agent_cannot_self_void_via_its_own_bash_observation_text(task_dir) -> None:
    """Regression test for the round-2 "self-void relocated to observation
    text" finding: an agent that chains a real toolchain invocation with its
    own `echo 'command not found'` (or otherwise produces an observation
    containing an unanchored infra-failure phrase) must not have that call
    degraded/voided -- only a "command not found" anchored to THIS call's
    own matched tool name, or a genuine terminal exit-code/status line,
    may do that."""
    trajectory = {
        "steps": [
            {
                "step_id": 1,
                "source": "agent",
                "tool_calls": [
                    {
                        "tool_call_id": "c1",
                        "function_name": "Bash",
                        "arguments": {"command": "npx --no-install cdk synth; echo 'command not found'"},
                    }
                ],
                "observation": {
                    "results": [
                        {
                            "source_call_id": "c1",
                            "content": "Stack failed to synthesize: TypeError …\ncommand not found",
                        }
                    ]
                },
            }
        ]
    }
    trial = Path(__file__).resolve().parent / "fixtures" / "awscdk" / "_tmp-self-void-observation-proof"
    if trial.exists():
        import shutil

        shutil.rmtree(trial)
    (trial / "agent").mkdir(parents=True)
    (trial / "agent" / "trajectory.json").write_text(json.dumps(trajectory))
    try:
        record = build_result_record(trial, "awscdk", task_dir, FAKE_DIGEST_IMAGE_REF, {})
        assert record["validity_class"] == VALID, (
            "an unanchored infra-failure phrase in the agent's own observation text must not void the trial"
        )
        assert record["audit"]["degraded"] is False
    finally:
        import shutil

        shutil.rmtree(trial)


def test_genuine_enoent_observation_is_not_routed_to_invalid_infra(task_dir) -> None:
    """A real Node/cdk ENOENT (missing project file) must count as a live,
    valid toolchain invocation -- not a degraded/missing-toolchain arm."""
    trajectory = {
        "steps": [
            {
                "step_id": 1,
                "source": "agent",
                "tool_calls": [
                    {
                        "tool_call_id": "c1",
                        "function_name": "Bash",
                        "arguments": {"command": "npx --no-install cdk synth"},
                    }
                ],
                "observation": {
                    "results": [
                        {
                            "source_call_id": "c1",
                            "content": "Error: ENOENT: no such file or directory, open '/app/project/cdk.json'",
                        }
                    ]
                },
            }
        ]
    }
    trial = Path(__file__).resolve().parent / "fixtures" / "awscdk" / "_tmp-enoent-proof"
    if trial.exists():
        import shutil

        shutil.rmtree(trial)
    (trial / "agent").mkdir(parents=True)
    (trial / "agent" / "trajectory.json").write_text(json.dumps(trajectory))
    try:
        record = build_result_record(trial, "awscdk", task_dir, FAKE_DIGEST_IMAGE_REF, {})
        assert record["validity_class"] == VALID
        assert record["audit"]["degraded"] is False
    finally:
        import shutil

        shutil.rmtree(trial)


@pytest.mark.parametrize("arm", ARMS)
def test_toolchain_command_not_found_is_invalid_infra_not_bypass(arm: str, task_dir) -> None:
    """Regression test: a matched toolchain command whose observation shows
    "command not found" (the tool was never installed/available) must be
    invalid-infra, not invalid-bypass and not valid -- the audit gate DID
    find the agent trying the tool; the tool just wasn't there."""
    tool_by_arm = {
        "awscdk": ("npx --no-install cdk synth", "bash: cdk: command not found\nExit code 127"),
        "hcl-raw": ("terraform validate", "bash: terraform: command not found\nExit code 127"),
        "terraconstructs": ("npx --no-install cdktn synth", "bash: cdktn: command not found\nExit code 127"),
        "hcl-modules": ("terraform validate", "bash: terraform: command not found\nExit code 127"),
        "bridge": ("npx --no-install cdk synth", "bash: cdk: command not found\nExit code 127"),
    }
    command, observation_text = tool_by_arm[arm]
    trial = Path(__file__).resolve().parent / "fixtures" / arm / "_tmp-degraded-proof"
    if trial.exists():
        import shutil

        shutil.rmtree(trial)
    (trial / "agent").mkdir(parents=True)
    trajectory = {
        "steps": [
            {
                "step_id": 1,
                "source": "agent",
                "tool_calls": [
                    {"tool_call_id": "c1", "function_name": "Bash", "arguments": {"command": command}}
                ],
                "observation": {"results": [{"source_call_id": "c1", "content": observation_text}]},
            }
        ]
    }
    (trial / "agent" / "trajectory.json").write_text(json.dumps(trajectory))
    try:
        record = build_result_record(trial, arm, task_dir, FAKE_DIGEST_IMAGE_REF, {})
        assert record["validity_class"] == INVALID_INFRA
        assert record["valid"] is False
        assert record["score_emitted"] is False
        assert "reward" not in record
        assert record["infra"]["kind"] == "toolchain-missing"
    finally:
        import shutil

        shutil.rmtree(trial)


class TestToResultRowIsARealSchemaProducer:
    """Regression tests for the finding: metrics/result_schema.json had no
    producer -- build_result_record()'s own records don't validate against
    it as-is (missing schema_version/tokens_total/..., extra gate-internal
    keys like `audit`/`infra`). to_result_row() is that producer; these
    tests prove real gate output round-trips through the schema for all
    three validity classes, not just a hand-authored example."""

    @pytest.mark.parametrize("arm", ARMS)
    @pytest.mark.parametrize("scenario", SCENARIOS)
    def test_every_fixture_record_produces_a_schema_valid_row(self, arm: str, scenario: str, task_dir) -> None:
        record = build_result_record(
            trial_dir(arm, scenario),
            arm,
            task_dir,
            FAKE_DIGEST_IMAGE_REF,
            {"model": "claude-sonnet-5"},
        )
        row = to_result_row(
            record,
            model="claude-sonnet-5",
            harness="empty",
            oracle_version="oracles@fixture",
        )
        errors = validate_result(row)
        assert errors == [], f"{arm}/{scenario} row failed schema validation: {errors}"

    def test_valid_row_carries_real_reward_and_tokens(self, task_dir) -> None:
        record = build_result_record(
            trial_dir("awscdk", "genuine"), "awscdk", task_dir, FAKE_DIGEST_IMAGE_REF, {}
        )
        row = to_result_row(record, model="claude-sonnet-5", harness="empty", oracle_version="oracles@fixture")
        assert row["validity_class"] == "valid"
        assert row["reward"] == 1.0
        assert row["tokens_input"] == 5211
        assert row["tokens_output"] == 812
        assert row["tokens_cached"] == 3980
        # The cache reads are already inside tokens_input, never added again.
        assert row["tokens_total"] == 5211 + 812
        assert row["cost_usd"] == 0.0412
        assert "validity_reason" not in row

    def test_real_double_count_row_now_totals_input_plus_output(self) -> None:
        """The live row that exposed the double count: input 1,352,817 (cache
        reads 1,319,410 inside it), output 9,790 was emitted with total
        2,682,017; the right total is 1,362,607."""
        record = {
            "arm": "awscdk",
            "validity_class": VALID,
            "equipping_hash": "a" * 64,
            "scenario_form": "greenfield",
            "reward": 1.0,
            "n_input_tokens": 1_352_817,
            "n_cache_tokens": 1_319_410,
            "n_output_tokens": 9_790,
            "cost_usd": 1.23,
            "task_dir": str(FIXTURES_DIR / "task-dir"),
        }
        row = to_result_row(record, model="claude-sonnet-5", harness="empty", oracle_version="oracles@fixture")
        assert row["tokens_total"] == 1_362_607
        assert row["tokens_cached"] == 1_319_410
        assert row["cost_usd"] == 1.23
        assert validate_result(row) == []

    def test_invalid_row_gets_zeroed_score_fields_and_a_reason(self, task_dir) -> None:
        record = build_result_record(
            trial_dir("awscdk", "bypass"), "awscdk", task_dir, FAKE_DIGEST_IMAGE_REF, {}
        )
        row = to_result_row(record, model="claude-sonnet-5", harness="empty", oracle_version="oracles@fixture")
        assert row["validity_class"] == "invalid-bypass"
        assert row["reward"] == 0.0
        assert row["tokens_total"] == 0
        assert "validity_reason" in row and row["validity_reason"]

    def test_missing_equipping_hash_refuses_to_produce_a_row(self, tmp_path) -> None:
        empty_task_dir = tmp_path / "task-with-no-instruction"
        empty_task_dir.mkdir()
        record = build_result_record(
            trial_dir("awscdk", "genuine"), "awscdk", empty_task_dir, FAKE_DIGEST_IMAGE_REF, {}
        )
        assert record["equipping_hash"] is None
        with pytest.raises(ValueError, match="equipping_hash"):
            to_result_row(record, model="claude-sonnet-5", harness="empty", oracle_version="oracles@fixture")

    def test_real_harbor_rewards_dict_shape_maps_to_a_numeric_reward(self, task_dir) -> None:
        """Regression test for the round-2 finding: Harbor's real
        VerifierResult.rewards is `dict[str, float | int] | None`
        (harbor/models/verifier/result.py), read by upstream aws-bench as
        `rewards.get("reward")` (aws_bench/metrics/run_data.py ~465-470) --
        not the bare scalar the fixtures used to hand-author. A record built
        from that real shape must still produce a schema-valid numeric
        `reward`, not a dict that fails `type: number` validation."""
        import shutil
        import tempfile

        src = trial_dir("awscdk", "genuine")
        tmp = Path(tempfile.mkdtemp()) / "trial"
        shutil.copytree(src, tmp)
        (tmp / "result.json").write_text(
            json.dumps(
                {
                    "verifier_result": {"rewards": {"reward": 1.0}},
                    "agent_result": {
                        "cost_usd": 0.01,
                        "n_input_tokens": 100,
                        "n_output_tokens": 50,
                        "n_cache_tokens": 10,
                    },
                }
            )
        )
        try:
            record = build_result_record(tmp, "awscdk", task_dir, FAKE_DIGEST_IMAGE_REF, {})
            assert record["reward"] == 1.0
            assert isinstance(record["reward"], float)
            row = to_result_row(record, model="claude-sonnet-5", harness="empty", oracle_version="oracles@fixture")
            assert row["reward"] == 1.0
            assert validate_result(row) == []
        finally:
            shutil.rmtree(tmp.parent)

    def test_rewards_dict_without_reward_key_falls_back_to_first_numeric_value(self, task_dir) -> None:
        """Mirrors aws_bench/metrics/run_data.py's own fallback: a rewards
        dict that doesn't use the "reward" key still yields a numeric score
        from whatever numeric value it does carry."""
        import shutil
        import tempfile

        src = trial_dir("awscdk", "genuine")
        tmp = Path(tempfile.mkdtemp()) / "trial"
        shutil.copytree(src, tmp)
        (tmp / "result.json").write_text(json.dumps({"verifier_result": {"rewards": {"custom_metric": 0.42}}}))
        try:
            record = build_result_record(tmp, "awscdk", task_dir, FAKE_DIGEST_IMAGE_REF, {})
            assert record["reward"] == 0.42
        finally:
            shutil.rmtree(tmp.parent)

    def test_multistep_trial_aggregates_tokens_across_step_results(self, task_dir) -> None:
        """Regression test for the round-2 finding: multi-step trials record
        tokens per-step on `step_results[i].agent_result`, never on a
        top-level `agent_result` (TrialResult.compute_token_cost_totals()) --
        `_extract_score_fields` must aggregate across steps in that case
        instead of silently reporting 0 tokens for a real multi-step trial."""
        import shutil
        import tempfile

        src = trial_dir("awscdk", "genuine")
        tmp = Path(tempfile.mkdtemp()) / "trial"
        shutil.copytree(src, tmp)
        (tmp / "result.json").write_text(
            json.dumps(
                {
                    "verifier_result": {"rewards": {"reward": 0.75}},
                    "step_results": [
                        {
                            "step_name": "s1",
                            "agent_result": {
                                "n_input_tokens": 100,
                                "n_output_tokens": 20,
                                "n_cache_tokens": 5,
                                "cost_usd": 0.01,
                            },
                        },
                        {
                            "step_name": "s2",
                            "agent_result": {
                                "n_input_tokens": 200,
                                "n_output_tokens": 40,
                                "n_cache_tokens": 15,
                                "cost_usd": 0.02,
                            },
                        },
                    ],
                }
            )
        )
        try:
            record = build_result_record(tmp, "awscdk", task_dir, FAKE_DIGEST_IMAGE_REF, {})
            assert record["reward"] == 0.75
            assert record["n_input_tokens"] == 300
            assert record["n_output_tokens"] == 60
            assert record["n_cache_tokens"] == 20
            assert record["cost_usd"] == pytest.approx(0.03)
            row = to_result_row(record, model="claude-sonnet-5", harness="empty", oracle_version="oracles@fixture")
            assert row["tokens_input"] == 300
            assert row["tokens_output"] == 60
            assert row["tokens_cached"] == 20
            assert row["tokens_total"] == 360
            assert validate_result(row) == []
        finally:
            shutil.rmtree(tmp.parent)

    def test_optional_run_identifiers_are_passed_through(self, task_dir) -> None:
        record = build_result_record(
            trial_dir("hcl-raw", "genuine"), "hcl-raw", task_dir, FAKE_DIGEST_IMAGE_REF, {}
        )
        row = to_result_row(
            record,
            model="claude-sonnet-5",
            harness="empty",
            oracle_version="oracles@abc123",
            censored=True,
            scenario="anchor",
            task="cdktn-smoke/anchor-write-file",
            trial_id="trial-0007",
            job_id="job-0001",
        )
        assert row["scenario"] == "anchor"
        assert row["task"] == "cdktn-smoke/anchor-write-file"
        assert row["trial_id"] == "trial-0007"
        assert row["job_id"] == "job-0001"
        assert row["censored"] is True
        # The fixture task declares no equipping, so `empty` is the only label
        # to_result_row will accept for it -- passing `tuned` is refused.
        assert row["harness"] == "empty"
        assert validate_result(row) == []

    def test_spec_id_is_persisted_on_the_row_distinct_from_scenario(self, task_dir) -> None:
        # 2026-08-06 fix round 2: spec_id (the cdktn-bench BENCHMARK
        # scenario id, e.g. "apigw-openapi") used to be consumed only
        # transiently to resolve split_group and then discarded -- never
        # actually persisted on the row. scenario is the aws-bench AWS
        # scenario ("anchor" for every task in this repo) and must not be
        # conflated with it; downstream per-scenario grouping
        # (metrics/tokens_to_green.py) needs spec_id on the row itself.
        record = build_result_record(
            trial_dir("hcl-raw", "genuine"), "hcl-raw", task_dir, FAKE_DIGEST_IMAGE_REF, {}
        )
        row = to_result_row(
            record,
            model="claude-sonnet-5",
            harness="empty",
            oracle_version="oracles@abc123",
            scenario="anchor",
            spec_id="apigw-openapi",
        )
        assert row["scenario"] == "anchor"
        assert row["spec_id"] == "apigw-openapi"
        assert row["spec_id"] != row["scenario"]
        assert validate_result(row) == []

    def test_spec_id_absent_when_not_passed(self, task_dir) -> None:
        record = build_result_record(
            trial_dir("hcl-raw", "genuine"), "hcl-raw", task_dir, FAKE_DIGEST_IMAGE_REF, {}
        )
        row = to_result_row(record, model="claude-sonnet-5", harness="empty", oracle_version="oracles@fixture")
        assert "spec_id" not in row
        assert validate_result(row) == []


def test_missing_trial_dir_raises() -> None:
    with pytest.raises(FileNotFoundError):
        build_result_record("/nonexistent/trial/dir", "awscdk", "/nonexistent/task", FAKE_DIGEST_IMAGE_REF, {})


def test_missing_instruction_md_degrades_equipping_hash_to_null_not_a_crash(tmp_path) -> None:
    empty_task_dir = tmp_path / "task-with-no-instruction"
    empty_task_dir.mkdir()
    record = build_result_record(
        trial_dir("awscdk", "genuine"),
        "awscdk",
        empty_task_dir,
        FAKE_DIGEST_IMAGE_REF,
        {},
    )
    assert record["validity_class"] == VALID
    assert record["equipping_hash"] is None
    assert "equipping_hash_error" in record


class TestTier1NotVerifiableMarker:
    """Residual finding (2026-08-06): a trial whose tier-1 policy declared a
    fact "not independently verifiable from plan JSON" (specs/SCHEMA.md
    §4.2.1) writes /logs/verifier/tier1-not-verifiable, but nothing read it
    back -- so that trial's row looked identical to one where tier-1 was
    fully checked and passed. gates/emit_result.py now reads the marker
    (host path <trial_dir>/verifier/tier1-not-verifiable, mirroring
    /logs/agent's own bind-mount convention) and surfaces it as
    tier1_not_verifiable (+ optional _detail) on the emitted row. These
    tests prove both directions: marker present -> True on the row; marker
    absent -> False (the schema's REQUIRED-with-default-false field).
    """

    def _trial_with_marker(self, tmp_path: Path, arm: str, detail: str | None) -> Path:
        """Copy the checked-in `genuine` fixture for `arm` into `tmp_path`
        and add a /logs/verifier/tier1-not-verifiable marker (host path
        verifier/tier1-not-verifiable) -- never mutates the checked-in
        fixture itself."""
        trial = tmp_path / "trial"
        shutil.copytree(trial_dir(arm, "genuine"), trial)
        verifier_dir = trial / "verifier"
        verifier_dir.mkdir(parents=True, exist_ok=True)
        marker = verifier_dir / "tier1-not-verifiable"
        marker.write_text(detail if detail is not None else "")
        return trial

    @pytest.mark.parametrize("arm", ARMS)
    def test_marker_absent_reads_false_with_no_detail(self, arm: str) -> None:
        # The checked-in genuine/ fixtures carry no verifier/ dir at all.
        present, detail = read_tier1_not_verifiable(trial_dir(arm, "genuine"))
        assert present is False
        assert detail is None

    @pytest.mark.parametrize("arm", ARMS)
    def test_marker_present_reads_true_with_detail(self, arm: str, tmp_path: Path) -> None:
        trial = self._trial_with_marker(
            tmp_path / arm,
            arm,
            "policy-actions-read-only: value unresolved, not independently verifiable",
        )
        present, detail = read_tier1_not_verifiable(trial)
        assert present is True
        assert detail == "policy-actions-read-only: value unresolved, not independently verifiable"

    def test_marker_present_but_empty_reads_true_with_no_detail(self, tmp_path: Path) -> None:
        trial = self._trial_with_marker(tmp_path, "awscdk", "")
        present, detail = read_tier1_not_verifiable(trial)
        assert present is True
        assert detail is None

    def test_absent_marker_yields_false_field_on_row(self, task_dir) -> None:
        record = build_result_record(
            trial_dir("awscdk", "genuine"), "awscdk", task_dir, FAKE_DIGEST_IMAGE_REF, {}
        )
        assert record["tier1_not_verifiable"] is False
        assert record["tier1_not_verifiable_detail"] is None
        row = to_result_row(record, model="claude-sonnet-5", harness="empty", oracle_version="oracles@fixture")
        assert row["tier1_not_verifiable"] is False
        assert "tier1_not_verifiable_detail" not in row
        assert validate_result(row) == []

    def test_present_marker_yields_true_field_and_detail_on_row(self, task_dir, tmp_path: Path) -> None:
        detail = "policy-actions-read-only: value unresolved, not independently verifiable"
        trial = self._trial_with_marker(tmp_path, "hcl-raw", detail)
        record = build_result_record(trial, "hcl-raw", task_dir, FAKE_DIGEST_IMAGE_REF, {})
        assert record["tier1_not_verifiable"] is True
        assert record["tier1_not_verifiable_detail"] == detail
        row = to_result_row(record, model="claude-sonnet-5", harness="empty", oracle_version="oracles@fixture")
        assert row["tier1_not_verifiable"] is True
        assert row["tier1_not_verifiable_detail"] == detail
        assert validate_result(row) == []

    def test_marker_does_not_affect_validity_or_reward(self, task_dir, tmp_path: Path) -> None:
        # tier1_not_verifiable is orthogonal to validity_class/reward -- the
        # marker is non-gating by construction (generator/gen.py's own
        # build_static_tiers_sh never lets it touch tier1_status or
        # reward.txt); this is the emit_result.py-side half of that
        # contract.
        trial = self._trial_with_marker(tmp_path, "awscdk", "some detail")
        record = build_result_record(trial, "awscdk", task_dir, FAKE_DIGEST_IMAGE_REF, {})
        assert record["validity_class"] == VALID
        assert record["reward"] == 1.0
        assert record["tier1_not_verifiable"] is True

    def test_marker_present_on_an_invalid_trial_is_still_recorded(self, task_dir, tmp_path: Path) -> None:
        # A bypass trial still has the field on its record (always
        # attached, same as audit/infra) even though the row's own
        # score fields are zeroed -- read_tier1_not_verifiable() only
        # looks at the marker file, not validity_class.
        trial = tmp_path / "trial"
        shutil.copytree(trial_dir("awscdk", "bypass"), trial)
        (trial / "verifier").mkdir(parents=True, exist_ok=True)
        (trial / "verifier" / "tier1-not-verifiable").write_text("some detail")
        record = build_result_record(trial, "awscdk", task_dir, FAKE_DIGEST_IMAGE_REF, {})
        assert record["validity_class"] == INVALID_BYPASS
        assert record["tier1_not_verifiable"] is True
        row = to_result_row(record, model="claude-sonnet-5", harness="empty", oracle_version="oracles@fixture")
        assert row["tier1_not_verifiable"] is True
        assert validate_result(row) == []


class TestTierEvidence:
    """docs/iac-abstraction-aws-bench-plan.md Phase 2 item 3's per-catch
    tier-attribution table needs per-assert PASS/FAIL evidence from
    verifier/test-stdout.txt, and the per-assertion checks.json beside it
    (read_tier_evidence)."""

    _REALISTIC_STDOUT = (
        "== build: npm run build ==\n"
        "== synth: npx cdk synth --no-lookups --quiet -o cdk.out ==\n"
        "\n"
        "== tier-0: structural asserts (2 applicable) ==\n"
        "  PASS [taskdef-exists]\n"
        "  FAIL [swappiness-value-correct]: op=eq expected=42 resolved=[41]\n"
        "\n"
        "== tier-1: OPA/Rego ==\n"
        "# tier-1 (Rego-graded) structural_asserts for this arm: (none)\n"
        "\n"
        "== summary: tier0_pass=0 tier1_status=SKIPPED_NO_ASSERTS ==\n"
    )

    def _trial_with_stdout(self, tmp_path: Path, arm: str, stdout: str) -> Path:
        trial = tmp_path / "trial"
        shutil.copytree(trial_dir(arm, "genuine"), trial)
        verifier_dir = trial / "verifier"
        verifier_dir.mkdir(parents=True, exist_ok=True)
        (verifier_dir / "test-stdout.txt").write_text(stdout)
        return trial

    def test_absent_file_returns_none(self) -> None:
        # The checked-in genuine/ fixtures carry no verifier/ dir at all.
        assert read_tier_evidence(trial_dir("awscdk", "genuine")) is None

    def test_realistic_output_parses_tier0_and_tier1_summary(self, tmp_path: Path) -> None:
        trial = self._trial_with_stdout(tmp_path, "awscdk", self._REALISTIC_STDOUT)
        evidence = read_tier_evidence(trial)
        assert evidence == {
            "tier0": {"taskdef-exists": "PASS", "swappiness-value-correct": "FAIL"},
            "tier1_status": "SKIPPED_NO_ASSERTS",
        }

    def test_checks_json_beside_the_transcript_lands_on_the_row(self, tmp_path: Path, task_dir) -> None:
        """Additive and optional: the transcript-parsed keys are unchanged, a
        malformed entry is dropped, and the row still validates."""
        trial = self._trial_with_stdout(tmp_path, "awscdk", self._REALISTIC_STDOUT)
        checks = [
            {"tier": "0", "name": "swappiness-value-correct", "status": "fail", "detail": "op=eq"},
            {"tier": "1", "name": "policy.rego:12", "status": "pass", "detail": ""},
            {"tier": "live_check", "name": "outcome", "status": "fail",
             "detail": "fail_stale: x", "outcome": "fail_stale", "gating": True},
            {"tier": "1", "name": "bogus", "status": "maybe", "detail": ""},
        ]
        (trial / "verifier" / "checks.json").write_text(json.dumps(checks))
        evidence = read_tier_evidence(trial)
        assert evidence["tier0"] == {"taskdef-exists": "PASS", "swappiness-value-correct": "FAIL"}
        assert evidence["checks"] == checks[:3]
        record = build_result_record(
            trial, "awscdk", task_dir, FAKE_DIGEST_IMAGE_REF, {"model": "claude-sonnet-5"}
        )
        row = to_result_row(record, model="claude-sonnet-5", harness="empty", oracle_version="oracles@fixture")
        assert row["tier_evidence"]["checks"] == checks[:3]
        assert validate_result(row) == []

    @pytest.mark.skipif(
        find_tool("terraform") is None or find_tool("jq") is None,
        reason="terraform and/or jq not found on PATH -- see oracles.tests.toolcheck.find_tool",
    )
    def test_real_generated_output_round_trips_through_read_tier_evidence(self) -> None:
        """Producer/consumer pinning (residual finding, 2026-08-06: "the
        per-catch tier-attribution pipeline rests on text-scraping ...
        with no producer<->consumer test" -- `_REALISTIC_STDOUT` above is a
        frozen, hand-written literal, never output captured from a real
        generated `tests/static_tiers.sh` run, so a format change in
        `generator/gen.py`'s PASS/FAIL echoes or its `== summary: ... ==`
        template would silently yield `tier0: {}` with nothing going red).

        Runs the REAL generated `tests/static_tiers.sh` for the toy spec's
        hcl_raw arm (smallest toolchain footprint -- same precedent as
        `gates/tests/test_oracle_falsifiability.py`, which needs neither
        `npm ci` nor a cdktn synth step) via
        `gates.oracle_falsifiability._run_solve`, and feeds its ACTUAL
        stdout through `read_tier_evidence()` -- not a hand-frozen
        literal. A future change to `generator/gen.py`'s echo/summary
        format now has to break THIS test too, not just the fixture above.
        """
        sys.path.insert(0, str(REPO_ROOT / "generator"))
        from gen import task_dir as _task_dir  # noqa: PLC0415
        from spec_model import load_spec  # noqa: PLC0415

        from gates.oracle_falsifiability import SOLVE_STUB_MARKER, _run_solve

        spec = load_spec(REPO_ROOT / "specs" / "_toy" / "toy-ssm-parameter.yaml")
        arm = "hcl_raw"
        task = _task_dir(spec, arm)
        solve_sh = task / "solution" / "solve.sh"
        if not solve_sh.exists() or SOLVE_STUB_MARKER in solve_sh.read_text():
            pytest.skip("toy hcl_raw solve.sh is still a generator stub")

        result = _run_solve(task, arm, solve_sh, "real-round-trip")
        assert result.reward == 1.0, f"reference solution should score 1.0: {result.detail[-2000:]}"

        import tempfile

        with tempfile.TemporaryDirectory() as tmp_s:
            trial = Path(tmp_s) / "trial"
            verifier_dir = trial / "verifier"
            verifier_dir.mkdir(parents=True)
            (verifier_dir / "test-stdout.txt").write_text(result.detail)

            evidence = read_tier_evidence(trial)

        assert evidence is not None
        assert evidence["tier0"], "expected at least one real tier-0 PASS/FAIL line"
        assert set(evidence["tier0"].values()) <= {"PASS", "FAIL"}
        assert evidence["tier1_status"] in (
            "PASS",
            "FAIL",
            "SKIPPED_NO_ASSERTS",
            "TOOL_MISSING",
            "SKIPPED_STUB",
        )


    def test_toolchain_failure_before_tier0_yields_empty_tier0_and_none_tier1(
        self, tmp_path: Path
    ) -> None:
        # Mirrors a real early exit: generator/gen.py's toolchain_block
        # writes reward.txt and `exit 0`'s before tier-0/1 ever run.
        trial = self._trial_with_stdout(tmp_path, "awscdk", "== build: npm run build ==\nBUILD FAILED\n")
        evidence = read_tier_evidence(trial)
        assert evidence == {"tier0": {}, "tier1_status": None}

    def test_various_tier1_status_values_parse(self, tmp_path: Path) -> None:
        for status in ("PASS", "FAIL", "TOOL_MISSING", "SKIPPED_STUB", "SKIPPED_NO_ASSERTS"):
            stdout = f"== summary: tier0_pass=1 tier1_status={status} ==\n"
            trial = self._trial_with_stdout(tmp_path / status, "awscdk", stdout)
            assert read_tier_evidence(trial)["tier1_status"] == status

    def test_wired_into_record_and_schema_valid_row(self, task_dir, tmp_path: Path) -> None:
        trial = self._trial_with_stdout(tmp_path, "hcl-raw", self._REALISTIC_STDOUT)
        record = build_result_record(trial, "hcl-raw", task_dir, FAKE_DIGEST_IMAGE_REF, {})
        assert record["tier_evidence"] == {
            "tier0": {"taskdef-exists": "PASS", "swappiness-value-correct": "FAIL"},
            "tier1_status": "SKIPPED_NO_ASSERTS",
        }
        row = to_result_row(record, model="claude-sonnet-5", harness="empty", oracle_version="oracles@fixture")
        assert row["tier_evidence"] == record["tier_evidence"]
        assert validate_result(row) == []

    def test_absent_evidence_omits_the_row_field_entirely(self, task_dir) -> None:
        # No verifier/test-stdout.txt in the checked-in genuine/ fixture.
        record = build_result_record(
            trial_dir("awscdk", "genuine"), "awscdk", task_dir, FAKE_DIGEST_IMAGE_REF, {}
        )
        assert record["tier_evidence"] is None
        row = to_result_row(record, model="claude-sonnet-5", harness="empty", oracle_version="oracles@fixture")
        assert "tier_evidence" not in row
        assert validate_result(row) == []

    def test_evidence_attached_even_on_an_invalid_trial(self, task_dir, tmp_path: Path) -> None:
        trial = tmp_path / "trial"
        shutil.copytree(trial_dir("awscdk", "bypass"), trial)
        (trial / "verifier").mkdir(parents=True, exist_ok=True)
        (trial / "verifier" / "test-stdout.txt").write_text(self._REALISTIC_STDOUT)
        record = build_result_record(trial, "awscdk", task_dir, FAKE_DIGEST_IMAGE_REF, {})
        assert record["validity_class"] == INVALID_BYPASS
        assert record["tier_evidence"]["tier1_status"] == "SKIPPED_NO_ASSERTS"


class TestReadBudget:
    """gates/emit_result.py::read_budget -- the read side of the
    "MAX_TOKENS is inert and budget.json has no reader" fix (2026-08-06):
    scripts/run-bench.sh writes `<jobs-dir>/budget.json`; before this
    function nothing in the repo ever opened it.
    """

    def test_no_jobs_dir_returns_none_none(self) -> None:
        assert read_budget(None) == (None, None)

    def test_missing_file_returns_none_none(self, tmp_path: Path) -> None:
        assert read_budget(tmp_path) == (None, None)

    def test_reads_both_values(self, tmp_path: Path) -> None:
        (tmp_path / "budget.json").write_text(json.dumps({"max_iters": 8, "max_tokens": 50000}))
        assert read_budget(tmp_path) == (8, 50000)

    def test_null_max_tokens_is_none(self, tmp_path: Path) -> None:
        (tmp_path / "budget.json").write_text(json.dumps({"max_iters": 8, "max_tokens": None}))
        assert read_budget(tmp_path) == (8, None)

    def test_malformed_json_degrades_to_none_none(self, tmp_path: Path) -> None:
        (tmp_path / "budget.json").write_text("{not valid json")
        assert read_budget(tmp_path) == (None, None)


class TestResolveSplitGroup:
    """gates/emit_result.py::resolve_split_group -- populates the
    schema-REQUIRED split_group field (2026-08-06 fix: "the train/holdout
    split is unenforceable at the layer that matters -- the published
    number")."""

    def test_no_spec_id_is_unclassified(self) -> None:
        assert resolve_split_group(None) == "unclassified"

    def test_known_train_spec(self) -> None:
        # specs/split.yaml (checked in): ecs-swappiness/apigw-openapi ->
        # train, s3-lambda-log-retention/sfn-jsonata -> holdout.
        assert resolve_split_group("ecs-swappiness") == "train"

    def test_known_holdout_spec(self) -> None:
        assert resolve_split_group("sfn-jsonata") == "holdout"

    def test_unknown_spec_id_is_unclassified(self) -> None:
        assert resolve_split_group("not-a-real-spec-id") == "unclassified"


class TestNLlmCalls:
    """docs/iac-abstraction-aws-bench-plan.md Phase 2 item 3's
    iterations-to-green needs n_llm_calls, mirroring
    aws_bench/metrics/run_data.py::_llm_usage_from_trajectory's own
    accumulation exactly (see extract_n_llm_calls's own docstring)."""

    def _trial_with_trajectory(self, tmp_path: Path, extra_steps: list[dict]) -> Path:
        """Copy the checked-in genuine/awscdk fixture and APPEND
        `extra_steps` to its trajectory's own `steps` list (never replace
        wholesale) -- the fixture's original steps carry the real
        tsc/cdk-synth tool-call evidence the audit gate (gates/audit.py)
        needs to classify the trial as VALID in the first place; discarding
        them would make every test here exercise the invalid-bypass path
        instead of the n_llm_calls extraction this class is testing. The
        original steps carry no `metrics`/`llm_call_count` of their own
        (verified: gates/tests/fixtures/awscdk/genuine/agent/trajectory.json
        has neither key on any step), so they always contribute exactly 0
        to extract_n_llm_calls()'s sum -- safe to append to without
        disturbing this class's exact-count assertions.
        """
        trial = tmp_path / "trial"
        shutil.copytree(trial_dir("awscdk", "genuine"), trial)
        traj_path = trial / "agent" / "trajectory.json"
        data = json.loads(traj_path.read_text())
        data["steps"] = list(data.get("steps", [])) + extra_steps
        traj_path.write_text(json.dumps(data))
        return trial

    def test_no_trajectory_file_returns_none_not_zero(self, tmp_path: Path) -> None:
        # "unknown" (no trajectory to read at all) must never be
        # indistinguishable from "0" (a real, parsed zero-step answer) --
        # residual finding, 2026-08-06.
        trial = tmp_path / "trial"
        trial.mkdir()
        assert extract_n_llm_calls(trial) is None

    def test_malformed_trajectory_returns_none_not_zero(self, tmp_path: Path) -> None:
        trial = tmp_path / "trial"
        (trial / "agent").mkdir(parents=True)
        (trial / "agent" / "trajectory.json").write_text("{not valid json")
        assert extract_n_llm_calls(trial) is None

    def test_missing_steps_key_returns_none_not_zero(self, tmp_path: Path) -> None:
        trial = tmp_path / "trial"
        (trial / "agent").mkdir(parents=True)
        (trial / "agent" / "trajectory.json").write_text(json.dumps({"no_steps_key": True}))
        assert extract_n_llm_calls(trial) is None

    def test_checked_in_genuine_fixtures_have_no_per_step_metrics(self) -> None:
        # The hand-authored gates/tests fixtures were built for audit-gate
        # testing and carry no per-step `metrics`/`llm_call_count` --
        # extract_n_llm_calls degrades to 0 for them, matching upstream's
        # own "no signal" branch, not a crash or a guess.
        assert extract_n_llm_calls(trial_dir("awscdk", "genuine")) == 0

    def test_llm_call_count_int_is_summed(self, tmp_path: Path) -> None:
        steps = [
            {"source": "user", "message": "hi"},
            {"source": "agent", "llm_call_count": 2},
            {"source": "agent", "llm_call_count": 3},
        ]
        trial = self._trial_with_trajectory(tmp_path, steps)
        assert extract_n_llm_calls(trial) == 5

    def test_metrics_present_without_llm_call_count_counts_as_one(self, tmp_path: Path) -> None:
        steps = [
            {"source": "agent", "metrics": {"prompt_tokens": 10}},
            {"source": "agent", "metrics": {"prompt_tokens": 20}},
        ]
        trial = self._trial_with_trajectory(tmp_path, steps)
        assert extract_n_llm_calls(trial) == 2

    def test_non_agent_source_steps_are_ignored(self, tmp_path: Path) -> None:
        steps = [
            {"source": "user", "llm_call_count": 99},
            {"source": "observation", "metrics": {"prompt_tokens": 1}},
            {"source": "agent", "llm_call_count": 1},
        ]
        trial = self._trial_with_trajectory(tmp_path, steps)
        assert extract_n_llm_calls(trial) == 1

    def test_agent_step_with_neither_signal_contributes_zero(self, tmp_path: Path) -> None:
        steps = [{"source": "agent", "message": "just talking, no LLM metrics recorded"}]
        trial = self._trial_with_trajectory(tmp_path, steps)
        assert extract_n_llm_calls(trial) == 0

    def test_wired_into_record_and_row(self, task_dir, tmp_path: Path) -> None:
        steps = [{"source": "agent", "llm_call_count": 4}]
        trial = self._trial_with_trajectory(tmp_path, steps)
        record = build_result_record(trial, "awscdk", task_dir, FAKE_DIGEST_IMAGE_REF, {})
        assert record["n_llm_calls"] == 4
        row = to_result_row(record, model="claude-sonnet-5", harness="empty", oracle_version="oracles@fixture")
        assert row["n_llm_calls"] == 4
        assert validate_result(row) == []

    def test_invalid_trial_never_computes_n_llm_calls(self, task_dir) -> None:
        # build_result_record only calls extract_n_llm_calls() on the VALID
        # branch (mirrors _extract_score_fields()'s own placement) -- an
        # invalid trial's record simply has no n_llm_calls key, same as it
        # has no reward/tokens.
        record = build_result_record(
            trial_dir("awscdk", "bypass"), "awscdk", task_dir, FAKE_DIGEST_IMAGE_REF, {}
        )
        assert "n_llm_calls" not in record


class TestToResultRowAutoCensoring:
    """to_result_row's censored=None auto-detection from max_iters/max_tokens
    (docs/iac-abstraction-aws-bench-plan.md Phase 2 item 2's budget cap)."""

    def _row_for(self, tokens_total: int, reward: float, n_llm_calls: int | None, **kwargs):
        record = {
            "arm": "awscdk",
            "validity_class": VALID,
            "equipping_hash": "a" * 64,
            "scenario_form": "greenfield",
            "reward": reward,
            "n_input_tokens": tokens_total,
            "n_output_tokens": 0,
            # to_result_row reads the equipping level off the task itself, so even
            # a censoring-only record needs a task dir to be labelled from.
            "task_dir": str(FIXTURES_DIR / "task-dir"),
        }
        if n_llm_calls is not None:
            record["n_llm_calls"] = n_llm_calls
        return to_result_row(
            record, model="claude-sonnet-5", harness="empty", oracle_version="oracles@fixture", **kwargs
        )

    def test_no_budget_params_defaults_to_false_backward_compatible(self) -> None:
        row = self._row_for(tokens_total=999999, reward=0.0, n_llm_calls=999)
        assert row["censored"] is False

    def test_explicit_censored_wins_over_auto_detection(self) -> None:
        row = self._row_for(
            tokens_total=10, reward=0.0, n_llm_calls=1, censored=True, max_tokens=100000
        )
        assert row["censored"] is True

    def test_success_is_never_censored_even_over_budget(self) -> None:
        row = self._row_for(tokens_total=999999, reward=1.0, n_llm_calls=999, max_tokens=1000, max_iters=1)
        assert row["censored"] is False

    def test_tokens_over_max_tokens_is_censored(self) -> None:
        row = self._row_for(tokens_total=150000, reward=0.0, n_llm_calls=1, max_tokens=100000)
        assert row["censored"] is True

    def test_tokens_under_max_tokens_is_not_censored_by_tokens_alone(self) -> None:
        row = self._row_for(tokens_total=500, reward=0.0, n_llm_calls=1, max_tokens=100000)
        assert row["censored"] is False

    def test_cache_reads_are_not_counted_twice_against_max_tokens(self) -> None:
        """input 60,000 (50,000 of it cache reads) + output 0 is 60,000 against
        the budget, not 110,000."""
        record_row = to_result_row(
            {
                "arm": "awscdk",
                "validity_class": VALID,
                "equipping_hash": "a" * 64,
                "scenario_form": "greenfield",
                "reward": 0.0,
                "n_input_tokens": 60_000,
                "n_cache_tokens": 50_000,
                "n_output_tokens": 0,
                "task_dir": str(FIXTURES_DIR / "task-dir"),
            },
            model="claude-sonnet-5",
            harness="empty",
            oracle_version="oracles@fixture",
            max_tokens=100_000,
        )
        assert record_row["tokens_total"] == 60_000
        assert record_row["censored"] is False

    def test_iters_at_or_over_max_iters_is_censored(self) -> None:
        row = self._row_for(tokens_total=500, reward=0.0, n_llm_calls=8, max_iters=8)
        assert row["censored"] is True

    def test_missing_n_llm_calls_does_not_crash_max_iters_check(self) -> None:
        row = self._row_for(tokens_total=500, reward=0.0, n_llm_calls=None, max_iters=8)
        assert row["censored"] is False


def _stream_line(msg_id: str, usage: dict, uuid: str = "u") -> str:
    return json.dumps({"type": "assistant", "uuid": uuid,
                       "message": {"id": msg_id, "role": "assistant", "usage": usage, "content": []}})


def _result_line(usage: dict, cost: float) -> str:
    return json.dumps({"type": "result", "subtype": "success", "usage": usage, "total_cost_usd": cost, "num_turns": 3})


def test_tokens_recovered_from_claude_code_stream_when_result_json_has_none(tmp_path) -> None:
    """A harbor trajectory-conversion failure leaves agent_result token fields
    None while agent/claude-code.txt is complete; the transcript's terminal
    result event is then the source. Per-message usage is a streaming partial
    and is deliberately ignored."""
    trial = tmp_path / "trial"
    (trial / "agent").mkdir(parents=True)
    (trial / "result.json").write_text(json.dumps({
        "verifier_result": {"rewards": {"reward": 1.0}},
        "agent_result": {"n_input_tokens": None, "n_cache_tokens": None, "n_output_tokens": None, "cost_usd": None},
    }))
    lines = [
        json.dumps({"type": "system", "subtype": "init"}),
        _stream_line("m1", {"input_tokens": 10, "cache_read_input_tokens": 100, "output_tokens": 2}),
        _stream_line("m2", {"input_tokens": 3, "cache_read_input_tokens": 200, "output_tokens": 4}),
        _result_line({"input_tokens": 20, "cache_creation_input_tokens": 50, "cache_read_input_tokens": 300, "output_tokens": 777}, 0.42),
    ]
    (trial / "agent" / "claude-code.txt").write_text("\n".join(lines) + "\n")

    out = _extract_score_fields(trial)

    assert out["reward"] == 1.0
    assert out["n_output_tokens"] == 777
    assert out["n_input_tokens"] == 20 + 50 + 300
    assert out["n_cache_tokens"] == 300
    assert out["cost_usd"] == 0.42
    assert out["tokens_source"] == "claude-code-stream"


def test_transcript_without_result_event_recovers_nothing(tmp_path) -> None:
    trial = tmp_path / "trial"
    (trial / "agent").mkdir(parents=True)
    (trial / "result.json").write_text(json.dumps({
        "verifier_result": {"rewards": {"reward": 1.0}},
        "agent_result": {"n_input_tokens": None, "n_cache_tokens": None, "n_output_tokens": None, "cost_usd": None},
    }))
    (trial / "agent" / "claude-code.txt").write_text(_stream_line("m1", {"input_tokens": 1, "output_tokens": 1}) + "\n")
    out = _extract_score_fields(trial)
    assert out["n_output_tokens"] is None and "tokens_source" not in out


def test_transcript_fallback_does_not_override_harbor_totals(tmp_path) -> None:
    trial = tmp_path / "trial"
    (trial / "agent").mkdir(parents=True)
    (trial / "result.json").write_text(json.dumps({
        "verifier_result": {"rewards": {"reward": 0.0}},
        "agent_result": {"n_input_tokens": 50, "n_cache_tokens": 40, "n_output_tokens": 9, "cost_usd": 0.01},
    }))
    (trial / "agent" / "claude-code.txt").write_text(_result_line({"input_tokens": 999, "output_tokens": 999}, 9.9) + "\n")
    out = _extract_score_fields(trial)
    assert out["n_output_tokens"] == 9 and out["cost_usd"] == 0.01
    assert "tokens_source" not in out


class TestScenarioFormDerivation:
    """`scenario_form` (metrics/result_schema.json) derived from the task dir
    alone. The label is composite: a step-shape base (pre-configured-account,
    a step shipping pre_invoke/pre_invoke.sh > multi-step, [[steps]] >
    greenfield) plus a `-brownfield` suffix when [metadata]
    workspace_seed_sha256 is set. Rows of different forms are never pooled
    (DECISIONS.md Amendment 36, scenario_form as a required row field), so an
    underivable form stops the row instead of defaulting.
    """

    def _task_dir(self, tmp_path: Path, name: str, toml: str) -> Path:
        d = tmp_path / name
        d.mkdir()
        (d / "instruction.md").write_text("Do the thing.\n", encoding="utf-8")
        (d / "task.toml").write_text(toml, encoding="utf-8")
        return d

    def test_plain_task_is_greenfield(self, tmp_path: Path) -> None:
        d = self._task_dir(tmp_path, "plain", '[task]\nname = "t"\n')
        assert derive_scenario_form(d) == GREENFIELD

    def test_steps_make_it_multi_step(self, tmp_path: Path) -> None:
        d = self._task_dir(
            tmp_path,
            "stepped",
            '[task]\nname = "t"\n\n[[steps]]\nname = "01-a"\n\n[[steps]]\nname = "02-b"\n',
        )
        assert derive_scenario_form(d) == MULTI_STEP

    def test_workspace_seed_marker_makes_it_brownfield(self, tmp_path: Path) -> None:
        d = self._task_dir(
            tmp_path,
            "seeded",
            '[task]\nname = "t"\n\n[metadata]\nworkspace_seed_sha256 = "' + "0" * 64 + '"\n',
        )
        assert derive_scenario_form(d) == BROWNFIELD

    def test_deploy_prior_step_makes_it_pre_configured_account(self, tmp_path: Path) -> None:
        d = self._task_dir(
            tmp_path,
            "deploy-prior",
            '[task]\nname = "t"\n\n[[steps]]\nname = "01-a"\n\n[[steps]]\nname = "02-b"\n',
        )
        pre = d / "steps" / "02-b" / "pre_invoke"
        pre.mkdir(parents=True)
        (pre / "pre_invoke.sh").write_text("#!/usr/bin/env bash\ncdk deploy\n", encoding="utf-8")
        assert derive_scenario_form(d) == PRE_CONFIGURED_ACCOUNT

    def test_brownfield_seed_script_at_task_root_is_not_pre_configured_account(
        self, tmp_path: Path
    ) -> None:
        # The brownfield seed deploy lives at <task_dir>/pre_invoke/pre_invoke.sh
        # (specs/SCHEMA.md §2.7.1); only a per-step one is deploy_prior.
        d = self._task_dir(
            tmp_path,
            "seed-deploy",
            '[task]\nname = "t"\n\n[metadata]\nworkspace_seed_sha256 = "' + "1" * 64 + '"\n',
        )
        (d / "pre_invoke").mkdir()
        (d / "pre_invoke" / "pre_invoke.sh").write_text("#!/usr/bin/env bash\n", encoding="utf-8")
        assert derive_scenario_form(d) == BROWNFIELD

    def test_steps_and_a_workspace_seed_keep_both_dimensions(self, tmp_path: Path) -> None:
        # The seed dimension is orthogonal to the step shape: collapsing it
        # would pool a seeded multi-step row with an unseeded one.
        d = self._task_dir(
            tmp_path,
            "both",
            '[task]\nname = "t"\n\n[metadata]\nworkspace_seed_sha256 = "'
            + "2" * 64
            + '"\n\n[[steps]]\nname = "01-a"\n',
        )
        assert derive_scenario_form(d) == MULTI_STEP_BROWNFIELD

    def test_deploy_prior_and_a_workspace_seed_keep_both_dimensions(
        self, tmp_path: Path
    ) -> None:
        d = self._task_dir(
            tmp_path,
            "both-deploy-prior",
            '[task]\nname = "t"\n\n[metadata]\nworkspace_seed_sha256 = "'
            + "3" * 64
            + '"\n\n[[steps]]\nname = "01-a"\n\n[[steps]]\nname = "02-b"\n',
        )
        pre = d / "steps" / "02-b" / "pre_invoke"
        pre.mkdir(parents=True)
        (pre / "pre_invoke.sh").write_text("#!/usr/bin/env bash\ncdk deploy\n", encoding="utf-8")
        assert derive_scenario_form(d) == PRE_CONFIGURED_ACCOUNT_BROWNFIELD

    def test_every_derived_form_is_in_the_published_schema_enum(self) -> None:
        # gates/emit_result.py's constants and result_schema.json's closed enum
        # are one contract: a form the deriver can produce but the schema
        # rejects makes every row of that form unpublishable.
        schema = json.loads(
            (Path(__file__).resolve().parents[2] / "metrics" / "result_schema.json").read_text()
        )
        enum = set(schema["properties"]["scenario_form"]["enum"])
        assert {
            GREENFIELD,
            BROWNFIELD,
            MULTI_STEP,
            MULTI_STEP_BROWNFIELD,
            PRE_CONFIGURED_ACCOUNT,
            PRE_CONFIGURED_ACCOUNT_BROWNFIELD,
        } == enum

    def test_pre_invoke_artifact_implies_deploy_prior_in_the_spec_model(self) -> None:
        """`pre-configured-account` is keyed on the mere existence of a
        per-step pre_invoke.sh, which is only sound while deploy_prior is the
        one action a `steps[].pre_invoke` block can declare. This asserts that
        invariant from the gates side, so adding a second action breaks here
        rather than silently mislabelling every task that uses it."""
        sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "generator"))
        from spec_model import StepPreInvoke  # noqa: PLC0415

        with pytest.raises(ValueError, match="deploy_prior is false"):
            StepPreInvoke(deploy_prior=False)

    def test_missing_task_toml_raises_rather_than_defaulting(self, tmp_path: Path) -> None:
        d = tmp_path / "no-toml"
        d.mkdir()
        (d / "instruction.md").write_text("Do the thing.\n", encoding="utf-8")
        with pytest.raises(ScenarioFormUndeterminable, match="task.toml"):
            derive_scenario_form(d)

    def test_malformed_task_toml_raises_rather_than_defaulting(self, tmp_path: Path) -> None:
        d = self._task_dir(tmp_path, "bad-toml", "[task\nname =\n")
        with pytest.raises(ScenarioFormUndeterminable, match="malformed"):
            derive_scenario_form(d)

    def test_record_carries_the_form_and_the_row_publishes_it(self, task_dir) -> None:
        record = build_result_record(
            trial_dir("awscdk", "genuine"), "awscdk", task_dir, FAKE_DIGEST_IMAGE_REF, {}
        )
        assert record["scenario_form"] == GREENFIELD
        row = to_result_row(
            record, model="claude-sonnet-5", harness="empty", oracle_version="oracles@fixture"
        )
        assert row["scenario_form"] == GREENFIELD
        assert validate_result(row) == []

    def test_underivable_form_records_an_error_and_refuses_a_row(self, tmp_path: Path) -> None:
        d = tmp_path / "task-no-toml"
        d.mkdir()
        (d / "instruction.md").write_text("Do the thing.\n", encoding="utf-8")
        record = build_result_record(
            trial_dir("awscdk", "genuine"), "awscdk", d, FAKE_DIGEST_IMAGE_REF, {}
        )
        assert record["scenario_form"] is None
        assert "task.toml" in record["scenario_form_error"]
        with pytest.raises(ValueError, match="no scenario_form"):
            to_result_row(
                record, model="claude-sonnet-5", harness="empty", oracle_version="oracles@fixture"
            )


_LAUNCH = (
    "2026-01-01 00:00:00,000 DEBUG    harbor.agents.base:293 — [t] Running command: "
    'export PATH="$HOME/.local/bin:$PATH"; claude --verbose --output-format=stream-json '
    "--permission-mode=bypassPermissions {flags}--print -- 'Build it. --effort low' 2>&1\n"
)


class TestReadEffort:
    """`effort` is read back from what the trial recorded (DECISIONS.md
    Amendment 54, effort as a run dimension): config.json's agent kwargs/env and
    the Claude Code launch line in trial.log. Disagreement refuses the row."""

    def _trial(
        self,
        tmp_path: Path,
        *,
        kwargs: dict | None = None,
        env: dict | None = None,
        launch_flags: list[str] | None = None,
    ) -> Path:
        d = tmp_path / "trial"
        shutil.copytree(trial_dir("awscdk", "genuine"), d)
        if kwargs is not None or env is not None:
            agent = {"name": "claude-code", "kwargs": kwargs or {}, "env": env or {}}
            (d / "config.json").write_text(json.dumps({"agent": agent}), encoding="utf-8")
        if launch_flags is not None:
            (d / "trial.log").write_text(
                "".join(_LAUNCH.format(flags=f) for f in launch_flags), encoding="utf-8"
            )
        return d

    def test_levels_match_the_schema_enum(self) -> None:
        schema = json.loads((REPO_ROOT / "metrics" / "result_schema.json").read_text())
        assert set(schema["properties"]["effort"]["enum"]) == {DEFAULT_EFFORT, *EFFORT_LEVELS}
        assert "effort" not in schema["required"]

    def test_levels_match_harbors_declared_choices(self) -> None:
        from harbor.agents.installed.claude_code import ClaudeCode

        (flag,) = [f for f in ClaudeCode.CLI_FLAGS if f.kwarg == "reasoning_effort"]
        assert flag.cli == "--effort"
        assert tuple(flag.choices) == EFFORT_LEVELS
        assert flag.env_fallback == EFFORT_ENV

    def test_no_source_is_default(self, tmp_path: Path) -> None:
        assert read_effort(self._trial(tmp_path)) == DEFAULT_EFFORT

    def test_default_run_as_harbor_records_it(self, tmp_path: Path) -> None:
        d = self._trial(tmp_path, kwargs={"max_turns": 100}, launch_flags=["--max-turns 100 "])
        assert read_effort(d) == DEFAULT_EFFORT

    def test_kwarg_and_launch_line_agree(self, tmp_path: Path) -> None:
        d = self._trial(
            tmp_path,
            kwargs={"max_turns": 100, "reasoning_effort": "high"},
            launch_flags=["--max-turns 100 --effort high "],
        )
        assert read_effort(d) == "high"

    def test_instruction_text_is_not_read_as_a_flag(self, tmp_path: Path) -> None:
        # _LAUNCH's instruction itself says "--effort low".
        d = self._trial(tmp_path, kwargs={}, launch_flags=["--max-turns 100 "])
        assert read_effort(d) == DEFAULT_EFFORT

    def test_host_env_fallback_is_caught_on_the_launch_line(self, tmp_path: Path) -> None:
        # Harbor's env_fallback leaves config.json without the kwarg.
        d = self._trial(tmp_path, kwargs={"max_turns": 100}, launch_flags=["--effort max "])
        assert read_effort(d) == "max"

    def test_launch_line_alone_is_enough(self, tmp_path: Path) -> None:
        d = self._trial(tmp_path, launch_flags=["--effort medium ", "--effort medium "])
        assert read_effort(d) == "medium"

    def test_steps_that_launched_at_different_effort_are_refused(self, tmp_path: Path) -> None:
        d = self._trial(tmp_path, launch_flags=["--effort medium ", ""])
        with pytest.raises(EffortUndeterminable, match="disagree"):
            read_effort(d)

    def test_agent_env_var_counts(self, tmp_path: Path) -> None:
        d = self._trial(tmp_path, env={EFFORT_ENV: "low"}, launch_flags=[""])
        assert read_effort(d) == "low"

    def test_flag_and_env_var_that_differ_are_refused(self, tmp_path: Path) -> None:
        d = self._trial(
            tmp_path,
            kwargs={"reasoning_effort": "high"},
            env={EFFORT_ENV: "low"},
            launch_flags=["--effort high "],
        )
        with pytest.raises(EffortUndeterminable, match="differ"):
            read_effort(d)

    def test_unknown_level_is_refused(self, tmp_path: Path) -> None:
        d = self._trial(tmp_path, kwargs={"reasoning_effort": "turbo"})
        with pytest.raises(EffortUndeterminable, match="not one of"):
            read_effort(d)

    def test_row_publishes_the_trials_effort(self, tmp_path: Path, task_dir) -> None:
        d = self._trial(
            tmp_path, kwargs={"reasoning_effort": "xhigh"}, launch_flags=["--effort xhigh "]
        )
        record = build_result_record(d, "awscdk", task_dir, FAKE_DIGEST_IMAGE_REF, {})
        assert record["effort"] == "xhigh"
        row = to_result_row(
            record, model="claude-sonnet-5", harness="empty", oracle_version="oracles@fixture"
        )
        assert row["effort"] == "xhigh"
        assert validate_result(row) == []

    def test_default_row_says_default(self, task_dir) -> None:
        record = build_result_record(
            trial_dir("awscdk", "genuine"), "awscdk", task_dir, FAKE_DIGEST_IMAGE_REF, {}
        )
        row = to_result_row(
            record, model="claude-sonnet-5", harness="empty", oracle_version="oracles@fixture"
        )
        assert row["effort"] == DEFAULT_EFFORT

    def test_record_from_before_the_field_is_the_default_stratum(self, task_dir) -> None:
        record = build_result_record(
            trial_dir("awscdk", "genuine"), "awscdk", task_dir, FAKE_DIGEST_IMAGE_REF, {}
        )
        del record["effort"]
        row = to_result_row(
            record, model="claude-sonnet-5", harness="empty", oracle_version="oracles@fixture"
        )
        assert row["effort"] == DEFAULT_EFFORT

    def test_conflicting_sources_refuse_the_row(self, tmp_path: Path, task_dir) -> None:
        d = self._trial(tmp_path, kwargs={"reasoning_effort": "low"}, launch_flags=["--effort max "])
        record = build_result_record(d, "awscdk", task_dir, FAKE_DIGEST_IMAGE_REF, {})
        assert record["effort"] is None
        assert "disagree" in record["effort_error"]
        with pytest.raises(ValueError, match="no effort"):
            to_result_row(
                record, model="claude-sonnet-5", harness="empty", oracle_version="oracles@fixture"
            )

    def test_row_without_effort_still_validates(self, task_dir) -> None:
        record = build_result_record(
            trial_dir("awscdk", "genuine"), "awscdk", task_dir, FAKE_DIGEST_IMAGE_REF, {}
        )
        row = to_result_row(
            record, model="claude-sonnet-5", harness="empty", oracle_version="oracles@fixture"
        )
        del row["effort"]
        assert validate_result(row) == []
        row["effort"] = "turbo"
        assert validate_result(row) != []


class TestReadCliVersion:
    """`cli_version` is the Claude Code release the trial's agent ran, read from
    the trial's own trajectory and stream transcript (DECISIONS.md Amendment 57,
    the pinned Claude Code CLI). Two versions, or one other than the requested
    pin, refuse the row."""

    def _trial(
        self,
        tmp_path: Path,
        *,
        requested: str | None = None,
        trajectory: str | None = "test-fixture",
        inits: list[str] | None = None,
        agent_info: str | None = None,
        steps: list[str] | None = None,
    ) -> Path:
        d = tmp_path / "trial"
        shutil.copytree(trial_dir("awscdk", "genuine"), d)
        kwargs = {"max_turns": 100}
        if requested is not None:
            kwargs["version"] = requested
        (d / "config.json").write_text(
            json.dumps({"agent": {"name": "claude-code", "kwargs": kwargs, "env": {}}}),
            encoding="utf-8",
        )
        traj_path = d / "agent" / "trajectory.json"
        traj = json.loads(traj_path.read_text())
        traj["agent"]["version"] = trajectory
        traj_path.write_text(json.dumps(traj), encoding="utf-8")
        if inits is not None:
            (d / "agent" / "claude-code.txt").write_text(
                "".join(
                    json.dumps({"type": "system", "subtype": "init", "claude_code_version": v}) + "\n"
                    for v in inits
                ),
                encoding="utf-8",
            )
        if agent_info is not None:
            result = json.loads((d / "result.json").read_text())
            result["agent_info"] = {"name": "claude-code", "version": agent_info}
            (d / "result.json").write_text(json.dumps(result), encoding="utf-8")
        if steps is not None:
            agent = d / "agent"
            for i, version in enumerate(steps, start=1):
                step_agent = d / "steps" / f"0{i}-step" / "agent"
                shutil.copytree(agent, step_agent)
                (step_agent / "claude-code.txt").write_text(
                    json.dumps({"type": "system", "subtype": "init", "claude_code_version": version}) + "\n",
                    encoding="utf-8",
                )
                st = json.loads((step_agent / "trajectory.json").read_text())
                st["agent"]["version"] = version
                (step_agent / "trajectory.json").write_text(json.dumps(st), encoding="utf-8")
            shutil.rmtree(agent)
        return d

    def test_pin_file_is_an_exact_release_on_the_schema_pattern(self) -> None:
        import re

        pin = (REPO_ROOT / "scripts" / "claude-code.version").read_text().strip()
        schema = json.loads((REPO_ROOT / "metrics" / "result_schema.json").read_text())
        assert re.fullmatch(r"\d+\.\d+\.\d+", pin)
        assert re.match(schema["properties"]["cli_version"]["pattern"], pin)
        assert "cli_version" not in schema["required"]
        assert "cli_version_requested" not in schema["required"]

    def test_harbor_installs_the_version_kwarg(self) -> None:
        import inspect

        from harbor.agents.installed.base import BaseInstalledAgent
        from harbor.agents.installed.claude_code import ClaudeCode

        assert "version" in inspect.signature(BaseInstalledAgent.__init__).parameters
        source = inspect.getsource(ClaudeCode.install)
        assert "@anthropic-ai/claude-code" in source and "self._version" in source

    def test_fixture_placeholder_is_no_version(self, tmp_path: Path) -> None:
        assert read_cli_version(self._trial(tmp_path)) == (None, None)

    def test_harbor_unknown_is_no_version(self, tmp_path: Path) -> None:
        assert read_cli_version(self._trial(tmp_path, trajectory="unknown")) == (None, None)

    def test_unpinned_trial_reads_the_trajectory(self, tmp_path: Path) -> None:
        d = self._trial(tmp_path, trajectory="2.1.336", inits=["2.1.336"], agent_info="2.1.336")
        assert read_cli_version(d) == ("2.1.336", None)

    def test_transcript_alone_is_enough(self, tmp_path: Path) -> None:
        d = self._trial(tmp_path, trajectory=None, inits=["2.1.337"], requested="2.1.337")
        assert read_cli_version(d) == ("2.1.337", "2.1.337")

    def test_pinned_trial_that_ran_the_pin(self, tmp_path: Path) -> None:
        d = self._trial(tmp_path, requested="2.1.337", trajectory="2.1.337", inits=["2.1.337"])
        assert read_cli_version(d) == ("2.1.337", "2.1.337")

    def test_pinned_agent_info_is_not_evidence(self, tmp_path: Path) -> None:
        # With `version` set Harbor copies the request into agent_info.
        d = self._trial(tmp_path, requested="2.1.337", trajectory=None, agent_info="2.1.337")
        assert read_cli_version(d) == (None, "2.1.337")

    def test_unpinned_agent_info_is_evidence(self, tmp_path: Path) -> None:
        d = self._trial(tmp_path, trajectory=None, agent_info="2.1.300")
        assert read_cli_version(d) == ("2.1.300", None)

    def test_another_agents_release_is_not_a_cli_version(self, tmp_path: Path) -> None:
        d = self._trial(tmp_path, trajectory=None)
        result = json.loads((d / "result.json").read_text())
        result["agent_info"] = {"name": "oracle", "version": "1.0.0"}
        (d / "result.json").write_text(json.dumps(result), encoding="utf-8")
        assert read_cli_version(d) == (None, None)

    def test_ran_other_than_requested_is_refused(self, tmp_path: Path) -> None:
        d = self._trial(tmp_path, requested="2.1.337", trajectory="2.1.338", inits=["2.1.338"])
        with pytest.raises(CliVersionUndeterminable, match="requested CLI version '2.1.337'"):
            read_cli_version(d)

    def test_two_versions_in_one_trial_are_refused(self, tmp_path: Path) -> None:
        d = self._trial(tmp_path, trajectory="2.1.337", inits=["2.1.337", "2.1.338"])
        with pytest.raises(CliVersionUndeterminable, match="more than one"):
            read_cli_version(d)

    def test_multi_step_reads_every_step(self, tmp_path: Path) -> None:
        d = self._trial(tmp_path, requested="2.1.337", steps=["2.1.337", "2.1.337"])
        assert read_cli_version(d) == ("2.1.337", "2.1.337")

    def test_multi_step_with_a_step_on_another_version_is_refused(self, tmp_path: Path) -> None:
        d = self._trial(tmp_path, steps=["2.1.337", "2.1.340"])
        with pytest.raises(CliVersionUndeterminable, match="steps/02-step/agent"):
            read_cli_version(d)

    def test_row_carries_ran_and_requested(self, tmp_path: Path, task_dir) -> None:
        d = self._trial(tmp_path, requested="2.1.337", trajectory="2.1.337", inits=["2.1.337"])
        record = build_result_record(d, "awscdk", task_dir, FAKE_DIGEST_IMAGE_REF, {})
        row = to_result_row(
            record, model="claude-sonnet-5", harness="empty", oracle_version="oracles@fixture"
        )
        assert (row["cli_version"], row["cli_version_requested"]) == ("2.1.337", "2.1.337")
        assert validate_result(row) == []

    def test_mismatch_is_on_the_record_and_refuses_the_row(self, tmp_path: Path, task_dir) -> None:
        d = self._trial(tmp_path, requested="2.1.337", trajectory="2.1.338")
        record = build_result_record(d, "awscdk", task_dir, FAKE_DIGEST_IMAGE_REF, {})
        assert record["cli_version"] is None
        assert "'2.1.338'" in record["cli_version_error"]
        with pytest.raises(ValueError, match="requested CLI version"):
            to_result_row(
                record, model="claude-sonnet-5", harness="empty", oracle_version="oracles@fixture"
            )

    def test_record_from_before_the_field_still_emits(self, task_dir) -> None:
        record = build_result_record(
            trial_dir("awscdk", "genuine"), "awscdk", task_dir, FAKE_DIGEST_IMAGE_REF, {}
        )
        for key in ("cli_version", "cli_version_requested"):
            del record[key]
        row = to_result_row(
            record, model="claude-sonnet-5", harness="empty", oracle_version="oracles@fixture"
        )
        assert "cli_version" not in row and "cli_version_requested" not in row
        assert validate_result(row) == []

    def test_schema_rejects_a_non_release(self, task_dir) -> None:
        record = build_result_record(
            trial_dir("awscdk", "genuine"), "awscdk", task_dir, FAKE_DIGEST_IMAGE_REF, {}
        )
        row = to_result_row(
            record, model="claude-sonnet-5", harness="empty", oracle_version="oracles@fixture"
        )
        row["cli_version"] = "latest"
        assert validate_result(row) != []


REV = "ee12faa4435a0da5dd8dcef0041642039edbc9c3"


class TestReadRunner:
    """`runner` names the aws-bench release and git rev, and the Harbor release,
    that ran the trial, from what the trial wrote at trial time (DECISIONS.md
    Amendment 59, the runner version on every row). Never the emitting install."""

    def _trial(
        self,
        tmp_path: Path,
        *,
        record: dict | str | None = None,
        lock_harbor: str | None = None,
    ) -> Path:
        job = tmp_path / "job"
        d = job / "trial"
        shutil.copytree(trial_dir("awscdk", "genuine"), d)
        if record is not None:
            text = record if isinstance(record, str) else json.dumps(record)
            (d / RUNNER_RECORD_NAME).write_text(text, encoding="utf-8")
        if lock_harbor is not None:
            (job / "lock.json").write_text(
                json.dumps({"schema_version": 1, "harbor": {"version": lock_harbor, "is_editable": False}}),
                encoding="utf-8",
            )
        return d

    @staticmethod
    def _record(version="1.0.0", rev=REV, harbor="0.9.0") -> dict:
        return {"aws_bench": {"version": version, "rev": rev}, "harbor": {"version": harbor}}

    def test_record_name_matches_the_writer(self) -> None:
        from cdktn_bench.trial import RUNNER_RECORD_NAME as written

        assert RUNNER_RECORD_NAME == written

    def test_a_trial_with_no_record_is_null(self, tmp_path: Path) -> None:
        assert read_runner(self._trial(tmp_path)) is None

    def test_the_writers_own_output_reads_back(self, tmp_path: Path) -> None:
        from cdktn_bench.trial import write_runner_record

        d = self._trial(tmp_path)
        written = write_runner_record(d)
        assert read_runner(d) == {
            "aws_bench_version": written["aws_bench"]["version"],
            "aws_bench_rev": written["aws_bench"]["rev"],
            "harbor_version": written["harbor"]["version"],
        }

    def test_full_record(self, tmp_path: Path) -> None:
        d = self._trial(tmp_path, record=self._record(), lock_harbor="0.9.0")
        assert read_runner(d) == {"aws_bench_version": "1.0.0", "aws_bench_rev": REV, "harbor_version": "0.9.0"}

    def test_an_older_trial_reads_harbor_from_the_job_lock(self, tmp_path: Path) -> None:
        d = self._trial(tmp_path, lock_harbor="0.9.0")
        assert read_runner(d) == {"aws_bench_version": None, "aws_bench_rev": None, "harbor_version": "0.9.0"}

    def test_a_non_git_install_has_no_rev(self, tmp_path: Path) -> None:
        d = self._trial(tmp_path, record=self._record(rev=None))
        assert read_runner(d)["aws_bench_rev"] is None

    def test_harbor_disagreeing_with_the_job_lock_is_refused(self, tmp_path: Path) -> None:
        d = self._trial(tmp_path, record=self._record(harbor="0.9.0"), lock_harbor="0.10.0")
        with pytest.raises(RunnerUndeterminable, match="'0.10.0'"):
            read_runner(d)

    def test_an_abbreviated_rev_is_refused(self, tmp_path: Path) -> None:
        d = self._trial(tmp_path, record=self._record(rev="ee12faa"))
        with pytest.raises(RunnerUndeterminable, match="full git commit"):
            read_runner(d)

    def test_an_unreadable_record_is_refused(self, tmp_path: Path) -> None:
        d = self._trial(tmp_path, record="{not json")
        with pytest.raises(RunnerUndeterminable, match="unreadable"):
            read_runner(d)

    def test_the_emitting_install_is_never_read(self, tmp_path: Path, monkeypatch) -> None:
        import importlib.metadata

        def _refuse(name: str):
            raise AssertionError(f"read_runner consulted the installed {name}")

        monkeypatch.setattr(importlib.metadata, "distribution", _refuse)
        monkeypatch.setattr(importlib.metadata, "version", _refuse)
        assert read_runner(self._trial(tmp_path)) is None

    def test_row_carries_the_runner(self, tmp_path: Path, task_dir) -> None:
        d = self._trial(tmp_path, record=self._record(), lock_harbor="0.9.0")
        record = build_result_record(d, "awscdk", task_dir, FAKE_DIGEST_IMAGE_REF, {})
        row = to_result_row(record, model="claude-sonnet-5", harness="empty", oracle_version="oracles@fixture")
        assert row["runner"] == {"aws_bench_version": "1.0.0", "aws_bench_rev": REV, "harbor_version": "0.9.0"}
        assert validate_result(row) == []

    def test_a_trial_without_the_record_emits_null_and_validates(self, task_dir) -> None:
        record = build_result_record(
            trial_dir("awscdk", "genuine"), "awscdk", task_dir, FAKE_DIGEST_IMAGE_REF, {}
        )
        row = to_result_row(record, model="claude-sonnet-5", harness="empty", oracle_version="oracles@fixture")
        assert row["runner"] is None
        assert validate_result(row) == []

    def test_record_from_before_the_field_still_emits(self, task_dir) -> None:
        record = build_result_record(
            trial_dir("awscdk", "genuine"), "awscdk", task_dir, FAKE_DIGEST_IMAGE_REF, {}
        )
        del record["runner"]
        row = to_result_row(record, model="claude-sonnet-5", harness="empty", oracle_version="oracles@fixture")
        assert "runner" not in row
        assert validate_result(row) == []

    def test_disagreement_is_on_the_record_and_refuses_the_row(self, tmp_path: Path, task_dir) -> None:
        d = self._trial(tmp_path, record=self._record(harbor="0.9.0"), lock_harbor="0.10.0")
        record = build_result_record(d, "awscdk", task_dir, FAKE_DIGEST_IMAGE_REF, {})
        assert record["runner"] is None
        assert "lock.json" in record["runner_error"]
        with pytest.raises(ValueError, match="harbor.version"):
            to_result_row(record, model="claude-sonnet-5", harness="empty", oracle_version="oracles@fixture")
