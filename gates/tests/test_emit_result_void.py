"""A trial the verifier voided is never a scored row (DECISIONS.md Amendment 35).

The generated verifier writes no reward file when AWS never answered (the
static-tier preflight, or a gating live check reporting `transient-exhausted`
/ `api-error`), so Harbor records `RewardFileNotFoundError` and no reward.
Before gates/emit_result.py read that refusal, the missing reward was filled
with 0.0 on a `valid` row: a wrong answer the agent never gave.
"""

from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest

from gates.emit_result import (
    INVALID_INFRA,
    VALID,
    build_result_record,
    read_verifier_void,
    to_result_row,
)
from gates.tests.conftest import trial_dir
from gates.tests.test_emit_result_multistep import _multistep_task_dir, _multistep_trial_dir
from metrics.validate_result import validate_result

FAKE_DIGEST_IMAGE_REF = "cdktn-bench/fixture@sha256:" + "0" * 64
REWARD_MISSING = {
    "exception_type": "RewardFileNotFoundError",
    "exception_message": "No reward file found",
    "exception_traceback": "",
    "occurred_at": "2026-12-16T00:00:00Z",
}


def _single_step(tmp_path: Path, *, reward: str | None, live: dict | None, markers: tuple[str, ...] = ()) -> Path:
    trial = tmp_path / "trial"
    shutil.copytree(trial_dir("awscdk", "genuine"), trial)
    result = json.loads((trial / "result.json").read_text())
    verifier = trial / "verifier"
    verifier.mkdir()
    (verifier / "test-stdout.txt").write_text("== summary: tier0_pass=1 tier1_status=PASS ==\n")
    if reward is None:
        result["verifier_result"] = None
        result["exception_info"] = REWARD_MISSING
    else:
        (verifier / "reward.txt").write_text(reward + "\n")
        result["verifier_result"] = {"rewards": {"reward": float(reward)}}
    (trial / "result.json").write_text(json.dumps(result))
    if live is not None:
        (verifier / "live_check-result.json").write_text(json.dumps(live))
    for marker in markers:
        (verifier / marker).write_text("marker\n")
    return trial


@pytest.mark.parametrize("kind", ["transient-exhausted", "api-error"])
def test_unanswered_live_check_voids_the_row(tmp_path: Path, task_dir: Path, kind: str) -> None:
    trial = _single_step(
        tmp_path, reward=None, live={"outcome": "not_verifiable", "not_verifiable_kind": kind, "note": "Read timeout"}
    )
    record = build_result_record(trial, "awscdk", task_dir, FAKE_DIGEST_IMAGE_REF, {})
    assert record["validity_class"] == INVALID_INFRA
    assert record["score_emitted"] is False
    assert record["infra"]["kind"] == f"verifier-void:live-check-unanswered:{kind}"
    row = to_result_row(record, model="claude-sonnet-5", harness="empty", oracle_version="oracles@fixture")
    assert row["validity_class"] == INVALID_INFRA
    assert "verifier voided" in row["validity_reason"]
    assert validate_result(row) == []


def test_aws_unavailable_voids_the_row(tmp_path: Path, task_dir: Path) -> None:
    trial = _single_step(tmp_path, reward=None, live=None, markers=("aws-unavailable",))
    record = build_result_record(trial, "awscdk", task_dir, FAKE_DIGEST_IMAGE_REF, {})
    assert record["validity_class"] == INVALID_INFRA
    assert record["infra"]["kind"] == "verifier-void:aws-unavailable"


def test_any_other_refusal_harbor_recorded_voids_the_row(tmp_path: Path, task_dir: Path) -> None:
    trial = _single_step(tmp_path, reward=None, live=None)
    assert read_verifier_void(trial)["kind"] == "no-reward"


def test_a_not_verifiable_the_account_explains_is_still_scored(tmp_path: Path, task_dir: Path) -> None:
    trial = _single_step(
        tmp_path, reward="0.0", live={"outcome": "not_verifiable", "not_verifiable_kind": "no-api-discovered"}
    )
    record = build_result_record(trial, "awscdk", task_dir, FAKE_DIGEST_IMAGE_REF, {})
    assert record["validity_class"] == VALID
    assert record["reward"] == 0.0


def test_a_scored_trial_is_never_read_as_void(tmp_path: Path) -> None:
    trial = _single_step(tmp_path, reward="1.0", live={"outcome": "pass"}, markers=("aws-unavailable",))
    assert read_verifier_void(trial) is None


def test_no_verifier_evidence_keeps_the_existing_treatment(task_dir: Path) -> None:
    assert read_verifier_void(trial_dir("awscdk", "bypass")) is None


def test_a_voided_final_step_voids_a_multistep_row(tmp_path: Path) -> None:
    trial = _multistep_trial_dir(tmp_path, rewards=(1.0, None), final_reward=None)
    task = _multistep_task_dir(tmp_path)
    result = json.loads((trial / "result.json").read_text())
    result["step_results"][-1]["exception_info"] = REWARD_MISSING
    (trial / "result.json").write_text(json.dumps(result))
    verifier = trial / "steps" / "02-change-request" / "verifier"
    (verifier / "test-stdout.txt").write_text("")
    (verifier / "live_check-result.json").write_text(
        json.dumps({"outcome": "not_verifiable", "not_verifiable_kind": "transient-exhausted"})
    )
    (trial / "steps" / "01-initial" / "verifier" / "reward.txt").write_text("1.0\n")
    record = build_result_record(trial, "awscdk", task, FAKE_DIGEST_IMAGE_REF, {})
    assert record["validity_class"] == INVALID_INFRA
    assert record["infra"]["kind"] == "verifier-void:live-check-unanswered:transient-exhausted"


def test_validate_refuses_a_valid_row_graded_on_an_unanswered_live_check(tmp_path: Path, task_dir: Path) -> None:
    trial = _single_step(
        tmp_path, reward="0.0", live={"outcome": "not_verifiable", "not_verifiable_kind": "no-api-discovered"}
    )
    (trial / "verifier" / "checks.json").write_text(json.dumps([
        {"tier": "live_check", "name": "outcome", "status": "not_verifiable",
         "detail": "not_verifiable: x", "outcome": "not_verifiable", "gating": True},
    ]))
    record = build_result_record(trial, "awscdk", task_dir, FAKE_DIGEST_IMAGE_REF, {})
    row = to_result_row(record, model="claude-sonnet-5", harness="empty", oracle_version="oracles@fixture")
    assert row["tier_evidence"]["checks"][0]["not_verifiable_kind"] == "no-api-discovered"
    assert validate_result(row) == []
    row["tier_evidence"]["checks"][0]["not_verifiable_kind"] = "transient-exhausted"
    errors = validate_result(row)
    assert len(errors) == 1 and "never answered" in errors[0]
