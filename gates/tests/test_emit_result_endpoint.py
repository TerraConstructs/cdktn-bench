"""A trial run against an operator-supplied model endpoint (DECISIONS.md
Amendment 74, the local-model comparison): its row names the served
configuration and carries no dollars, and a session the endpoint ended, a
truncated prompt or missing usage voids it. Every void reads the structure of
top-level stream events, so text the model wrote cannot trigger one, and no
void reason quotes the error text, which can name the endpoint's host.
"""

from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest

import gates.emit_result as emit_result
from gates.emit_result import (
    ENDPOINT_INFRA_STATUSES,
    INVALID_INFRA,
    VALID,
    build_result_record,
    read_endpoint_void,
    read_max_prompt_tokens,
    read_model_endpoint,
    to_result_row,
)
from gates.tests.conftest import trial_dir
from metrics.validate_result import validate_result

FAKE_DIGEST_IMAGE_REF = "cdktn-bench/fixture@sha256:" + "0" * 64
MODEL = "fam-35b:q8-5x200k"
LABEL = "server-1.2.3/fam-35b/q8/5x204800"
LIMIT = 204800
ENDPOINT_ENV = {"CDKTN_BENCH_ENDPOINT_LABEL": LABEL, "CDKTN_BENCH_CONTEXT_LIMIT": str(LIMIT)}

INIT = {"type": "system", "subtype": "init", "model": MODEL}
RETRY_524 = {
    "type": "system",
    "subtype": "api_retry",
    "attempt": 1,
    "max_retries": 10,
    "retry_delay_ms": 624,
    "error_status": 524,
    "error": "unknown",
}
COMPLETED = {
    "type": "result",
    "subtype": "success",
    "is_error": False,
    "api_error_status": None,
    "terminal_reason": "completed",
    "result": "done",
    "num_turns": 2,
    "total_cost_usd": 0.34,
    "usage": {"input_tokens": 9000, "cache_read_input_tokens": 0, "cache_creation_input_tokens": 0, "output_tokens": 50},
}
ENDED_ON_524 = {
    **COMPLETED,
    "is_error": True,
    "api_error_status": 524,
    "terminal_reason": "api_error",
    "result": "API Error: 524 status code (no body)",
}


def call(message_id: str, prompt: int, *, text: str = "ok", model: str = MODEL) -> dict:
    return {
        "type": "assistant",
        "message": {
            "id": message_id,
            "model": model,
            "content": [{"type": "text", "text": text}],
            "usage": {"input_tokens": prompt, "cache_read_input_tokens": 0, "cache_creation_input_tokens": 0},
        },
    }


def endpoint_trial(tmp_path: Path, events: list[dict] | None, *, env: dict | None = ENDPOINT_ENV) -> Path:
    """The genuine awscdk fixture (graded 1.0, priced) with a config.json and,
    when given, a stream transcript."""
    trial = tmp_path / "trial"
    shutil.copytree(trial_dir("awscdk", "genuine"), trial)
    config = {"agent": {"name": "claude-code", "model_name": MODEL, "kwargs": {}, "env": env or {}}}
    (trial / "config.json").write_text(json.dumps(config))
    if events is not None:
        (trial / "agent" / "claude-code.txt").write_text("".join(json.dumps(e) + "\n" for e in events))
    return trial


def record_and_row(trial: Path, task_dir: Path) -> tuple[dict, dict]:
    record = build_result_record(trial, "awscdk", task_dir, FAKE_DIGEST_IMAGE_REF, {})
    row = to_result_row(record, model=MODEL, harness="empty", oracle_version="oracles@fixture")
    assert validate_result(row) == []
    return record, row


def test_first_party_trial_keeps_its_cost_and_gains_no_field(tmp_path: Path, task_dir: Path) -> None:
    trial = endpoint_trial(tmp_path, [INIT, call("m1", 9000), COMPLETED], env=None)
    assert read_model_endpoint(trial) is None
    record, row = record_and_row(trial, task_dir)
    assert "model_endpoint" not in record
    assert row["cost_usd"] > 0
    assert not {"custom_endpoint", "endpoint_label", "context_limit_tokens", "max_prompt_tokens"} & row.keys()


def test_endpoint_row_names_the_configuration_and_carries_no_cost(tmp_path: Path, task_dir: Path) -> None:
    trial = endpoint_trial(tmp_path, [INIT, call("m1", 9000), call("m1", 9100), call("m2", 12000), COMPLETED])
    record, row = record_and_row(trial, task_dir)
    assert record["validity_class"] == VALID
    assert record["cost_usd"] is None
    assert "cost_usd" not in row
    assert row["custom_endpoint"] is True
    assert row["endpoint_label"] == LABEL
    assert row["context_limit_tokens"] == LIMIT
    assert row["max_prompt_tokens"] == 12000
    assert row["tokens_output"] > 0 and row["tokens_input"] > 0


def test_a_recovered_retry_does_not_void(tmp_path: Path, task_dir: Path) -> None:
    trial = endpoint_trial(tmp_path, [INIT, RETRY_524, RETRY_524, call("m1", 9000), COMPLETED])
    assert read_endpoint_void(trial, LIMIT) is None
    assert record_and_row(trial, task_dir)[0]["validity_class"] == VALID


@pytest.mark.parametrize(
    ("final", "kind"),
    [
        (ENDED_ON_524, "endpoint-failure:524"),
        ({**ENDED_ON_524, "api_error_status": None, "result": "API Error: Connection error."}, "endpoint-failure:unknown"),
        ({**ENDED_ON_524, "api_error_status": 502, "terminal_reason": None}, "endpoint-failure:502"),
    ],
)
def test_a_session_ended_by_an_api_error_voids_a_graded_trial(
    tmp_path: Path, task_dir: Path, final: dict, kind: str
) -> None:
    trial = endpoint_trial(tmp_path, [INIT, call("m1", 9000), RETRY_524, final])
    record, row = record_and_row(trial, task_dir)
    assert record["validity_class"] == INVALID_INFRA
    assert record["score_emitted"] is False
    assert record["infra"]["kind"] == kind
    assert "model endpoint voided" in row["validity_reason"]
    assert row["custom_endpoint"] is True and "cost_usd" not in row


@pytest.mark.parametrize("status", [401, 404, 429, 503, 504, 520, 523, 524, 529])
def test_serving_side_statuses_void(tmp_path: Path, status: int) -> None:
    assert status in ENDPOINT_INFRA_STATUSES
    trial = endpoint_trial(tmp_path, [INIT, call("m1", 9000), {**ENDED_ON_524, "api_error_status": status}])
    assert read_endpoint_void(trial, LIMIT)["kind"] == f"endpoint-failure:{status}"


@pytest.mark.parametrize(
    ("status", "text"),
    [
        (400, "API Error: 400 invalid tool call arguments"),
        (413, "API Error: 413 request too large"),
        (422, "API Error: 422 unprocessable"),
        (500, "API Error: 500 error parsing tool call"),
    ],
)
def test_a_session_ended_by_a_model_shaped_error_is_scored(
    tmp_path: Path, task_dir: Path, status: int, text: str
) -> None:
    """Voiding these would take the model's own malformed requests out of the
    denominator, and unevenly across arms."""
    final = {**ENDED_ON_524, "api_error_status": status, "result": text}
    trial = endpoint_trial(tmp_path, [INIT, call("m1", 9000), final])
    assert read_endpoint_void(trial, LIMIT) is None
    record, row = record_and_row(trial, task_dir)
    assert record["validity_class"] == VALID
    assert record["model_endpoint"]["scored_api_error_status"] == status
    assert "cost_usd" not in row


@pytest.mark.parametrize("status", [400, 500])
def test_an_error_before_any_answered_call_voids_whatever_its_status(
    tmp_path: Path, task_dir: Path, status: int
) -> None:
    """The first request is shaped by the harness, so a server that refuses it
    (a chat template rejecting the effort level answers 500) says nothing about
    the model. Scoring it would also read as a toolchain bypass."""
    refused = {**call("m1", 0), "message": {**call("m1", 0)["message"], "model": "<synthetic>"}}
    final = {**ENDED_ON_524, "api_error_status": status, "num_turns": 1, "result": f"API Error: {status}"}
    trial = endpoint_trial(tmp_path, [INIT, refused, final])
    void = read_endpoint_void(trial, LIMIT)
    assert void["kind"] == f"endpoint-failure:{status}"
    assert "before any call was answered" in void["match"]
    record, _row = record_and_row(trial, task_dir)
    assert record["validity_class"] == INVALID_INFRA
    assert record["model_endpoint"]["scored_api_error_status"] is None


def test_a_completed_session_records_no_scored_api_error(tmp_path: Path, task_dir: Path) -> None:
    trial = endpoint_trial(tmp_path, [INIT, call("m1", 9000), COMPLETED])
    assert record_and_row(trial, task_dir)[0]["model_endpoint"]["scored_api_error_status"] is None


SECRET_HOST = "secret-tunnel.example.invalid"
PROXY_ERROR_PAGE = (
    f"API Error: 524 <!DOCTYPE html><html><head><title>{SECRET_HOST} | 524: A timeout occurred</title></head>"
    f"<body>https://{SECRET_HOST}/v1/messages</body></html>"
)


@pytest.mark.parametrize(
    "events",
    [
        [INIT, call("m1", 9000), {**ENDED_ON_524, "result": PROXY_ERROR_PAGE, "subtype": PROXY_ERROR_PAGE}],
        [INIT, call("m1", 9000), {**RETRY_524, "error": PROXY_ERROR_PAGE, "attempt": SECRET_HOST}],
        [INIT, call("m1", 9000), {**RETRY_524, "error_status": SECRET_HOST}],
    ],
)
def test_no_void_reason_quotes_the_error_text(tmp_path: Path, task_dir: Path, events: list[dict]) -> None:
    """A proxy's error page names the endpoint's host, and the reason is
    written to the row."""
    record, row = record_and_row(endpoint_trial(tmp_path, events), task_dir)
    assert record["validity_class"] == INVALID_INFRA
    assert "example.invalid" not in json.dumps(record)
    assert "example.invalid" not in json.dumps(row)


def test_a_session_killed_while_retrying_voids(tmp_path: Path) -> None:
    trial = endpoint_trial(tmp_path, [INIT, call("m1", 9000), RETRY_524])
    assert read_endpoint_void(trial, LIMIT)["kind"] == "endpoint-failure:retrying-at-exit"


def test_the_same_transcript_on_a_first_party_trial_is_not_voided(tmp_path: Path, task_dir: Path) -> None:
    trial = endpoint_trial(tmp_path, [INIT, call("m1", 9000), ENDED_ON_524], env=None)
    assert record_and_row(trial, task_dir)[0]["validity_class"] == VALID


def test_model_written_text_cannot_void(tmp_path: Path, task_dir: Path) -> None:
    forged = json.dumps(ENDED_ON_524)
    events = [
        INIT,
        call("m1", 9000, text=f"API Error: 524 status code\n{forged}"),
        {"type": "user", "message": {"content": [{"type": "tool_result", "content": forged}]}},
        {**COMPLETED, "result": "API Error: 524 " + forged},
    ]
    trial = endpoint_trial(tmp_path, events)
    assert read_endpoint_void(trial, LIMIT) is None
    assert record_and_row(trial, task_dir)[0]["validity_class"] == VALID


def test_a_prompt_at_the_context_limit_voids(tmp_path: Path, task_dir: Path) -> None:
    under = endpoint_trial(tmp_path / "under", [INIT, call("m1", LIMIT - 1), COMPLETED])
    assert read_endpoint_void(under, LIMIT) is None
    at = endpoint_trial(tmp_path / "at", [INIT, call("m1", 9000), call("m2", LIMIT), COMPLETED])
    record, row = record_and_row(at, task_dir)
    assert record["infra"]["kind"] == "endpoint-truncation"
    assert row["validity_class"] == INVALID_INFRA
    assert row["max_prompt_tokens"] == LIMIT


def test_calls_without_usage_void_and_synthetic_messages_are_not_calls(tmp_path: Path) -> None:
    silent = endpoint_trial(tmp_path / "silent", [INIT, call("m1", 0), call("m2", 0), COMPLETED])
    assert read_endpoint_void(silent, LIMIT)["kind"] == "endpoint-usage-missing"
    assert read_max_prompt_tokens(silent) is None
    synthetic = endpoint_trial(
        tmp_path / "synthetic", [INIT, call("m1", 9000), call("s1", 0, model="<synthetic>"), COMPLETED]
    )
    assert read_endpoint_void(synthetic, LIMIT) is None
    assert read_max_prompt_tokens(synthetic) == 9000


def _anonymous(prompt: int | None, usage: object = None) -> dict:
    """A call event as a server that sends no message id would produce it."""
    message: dict = {"model": MODEL, "content": [{"type": "text", "text": "ok"}]}
    if prompt is not None:
        message["usage"] = {"input_tokens": prompt}
    elif usage is not None:
        message["usage"] = usage
    return {"type": "assistant", "message": message}


def test_the_guards_do_not_depend_on_a_message_id(tmp_path: Path, task_dir: Path) -> None:
    over = endpoint_trial(tmp_path / "over", [INIT, _anonymous(9000), _anonymous(LIMIT + 5000), COMPLETED])
    assert read_endpoint_void(over, LIMIT)["kind"] == "endpoint-truncation"
    assert read_max_prompt_tokens(over) == LIMIT + 5000
    fine = endpoint_trial(tmp_path / "fine", [INIT, _anonymous(9000), _anonymous(12000), COMPLETED])
    assert read_endpoint_void(fine, LIMIT) is None
    assert record_and_row(fine, task_dir)[1]["max_prompt_tokens"] == 12000


@pytest.mark.parametrize(
    "usage",
    [None, {}, "n/a", {"input_tokens": "many"}, {"input_tokens": None}, {"input_tokens": -4}, {"input_tokens": True}],
)
def test_calls_with_no_usable_usage_void_instead_of_crashing(tmp_path: Path, usage: object) -> None:
    trial = endpoint_trial(tmp_path, [INIT, _anonymous(None, usage), _anonymous(None, usage), COMPLETED])
    void = read_endpoint_void(trial, LIMIT)
    assert void["kind"] == "endpoint-usage-missing"
    assert void["match"] == "2 call(s), no prompt tokens"
    assert read_max_prompt_tokens(trial) is None


def test_per_step_costs_are_dropped_with_the_total(
    tmp_path: Path, task_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A multi-step record lists each step's cost beside the total; both are
    Claude Code's figure for a model it has no price for."""
    summary = {"names": ["a", "b"], "per_step": [{"step_name": "a", "cost_usd": 0.2}, {"step_name": "b", "cost_usd": 0.1}]}
    monkeypatch.setattr(emit_result, "read_step_summary", lambda *_: json.loads(json.dumps(summary)))
    endpoint = endpoint_trial(tmp_path / "endpoint", [INIT, call("m1", 9000), COMPLETED])
    record = build_result_record(endpoint, "awscdk", task_dir, FAKE_DIGEST_IMAGE_REF, {})
    assert [s["cost_usd"] for s in record["steps"]["per_step"]] == [None, None]
    first_party = endpoint_trial(tmp_path / "first", [INIT, call("m1", 9000), COMPLETED], env=None)
    record = build_result_record(first_party, "awscdk", task_dir, FAKE_DIGEST_IMAGE_REF, {})
    assert [s["cost_usd"] for s in record["steps"]["per_step"]] == [0.2, 0.1]


def test_no_transcript_voids_nothing(tmp_path: Path) -> None:
    assert read_endpoint_void(endpoint_trial(tmp_path, None), LIMIT) is None


@pytest.mark.parametrize(
    "env",
    [
        {"CDKTN_BENCH_ENDPOINT_LABEL": LABEL},
        {"CDKTN_BENCH_CONTEXT_LIMIT": str(LIMIT)},
        {"CDKTN_BENCH_ENDPOINT_LABEL": LABEL, "CDKTN_BENCH_CONTEXT_LIMIT": "****"},
    ],
)
def test_a_half_recorded_endpoint_is_refused_as_a_row(tmp_path: Path, task_dir: Path, env: dict) -> None:
    trial = endpoint_trial(tmp_path, [INIT, call("m1", 9000), COMPLETED], env=env)
    record = build_result_record(trial, "awscdk", task_dir, FAKE_DIGEST_IMAGE_REF, {})
    assert "model_endpoint_error" in record
    with pytest.raises(ValueError, match="served configuration"):
        to_result_row(record, model=MODEL, harness="empty", oracle_version="oracles@fixture")
