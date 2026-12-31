"""Tests for metrics/validate_result.py — schema round-trip."""

from __future__ import annotations

import copy
import json
from pathlib import Path

import pytest
from validate_result import load_schema, main, validate_result

EXAMPLE_PATH = Path(__file__).with_name("examples") / "valid-result.json"

VALID_ROW = {
    "schema_version": "1.1",
    "scenario_form": "greenfield",
    "equipping_hash": "a" * 64,
    "oracle_version": "oracles@0000000",
    "arm": "awscdk",
    "model": "claude-sonnet-5",
    "harness": "empty",
    "validity_class": "valid",
    "split_group": "train",
    "tokens_input": 1000,
    "tokens_output": 200,
    "tokens_total": 1200,
    "reward": 1.0,
    "censored": False,
    "tier1_not_verifiable": False,
}


def test_schema_itself_is_well_formed():
    # load_schema() calling validate_result() below already exercises
    # jsonschema's own check_schema(); this is a direct, explicit check.
    import jsonschema

    schema = load_schema()
    jsonschema.validators.validator_for(schema).check_schema(schema)


def test_valid_row_round_trips_clean():
    assert validate_result(VALID_ROW) == []


def test_checked_in_example_fixture_is_valid():
    row = json.loads(EXAMPLE_PATH.read_text(encoding="utf-8"))
    assert validate_result(row) == []


@pytest.mark.parametrize(
    "missing_field",
    [
        "equipping_hash",
        "oracle_version",
        "arm",
        "model",
        "harness",
        "validity_class",
        "tokens_input",
        "tokens_output",
        "tokens_total",
        "reward",
        "censored",
        "tier1_not_verifiable",
    ],
)
def test_missing_required_field_is_rejected(missing_field):
    row = copy.deepcopy(VALID_ROW)
    del row[missing_field]
    errors = validate_result(row)
    assert errors, f"expected an error when {missing_field!r} is missing"
    assert any(missing_field in e for e in errors)


def test_bad_equipping_hash_shape_is_rejected():
    row = copy.deepcopy(VALID_ROW)
    row["equipping_hash"] = "not-a-hex-digest"
    errors = validate_result(row)
    assert errors
    assert any("equipping_hash" in e for e in errors)


def test_unknown_arm_is_rejected():
    row = copy.deepcopy(VALID_ROW)
    row["arm"] = "pulumi"  # explicitly excluded arm, DECISIONS.md Amendment 2
    errors = validate_result(row)
    assert errors
    assert any("arm" in e for e in errors)


def test_unknown_harness_is_rejected():
    row = copy.deepcopy(VALID_ROW)
    row["harness"] = "partially-tuned"
    errors = validate_result(row)
    assert errors


def test_unknown_validity_class_is_rejected():
    row = copy.deepcopy(VALID_ROW)
    row["validity_class"] = "sort-of-valid"
    errors = validate_result(row)
    assert errors


def test_reward_out_of_range_is_rejected():
    row = copy.deepcopy(VALID_ROW)
    row["reward"] = 1.5
    errors = validate_result(row)
    assert errors


def test_censored_must_be_boolean():
    row = copy.deepcopy(VALID_ROW)
    row["censored"] = "false"  # string, not bool
    errors = validate_result(row)
    assert errors


def test_tier1_not_verifiable_must_be_boolean():
    row = copy.deepcopy(VALID_ROW)
    row["tier1_not_verifiable"] = "true"  # string, not bool
    errors = validate_result(row)
    assert errors
    assert any("tier1_not_verifiable" in e for e in errors)


def test_tier1_not_verifiable_true_with_detail_accepted():
    row = copy.deepcopy(VALID_ROW)
    row["tier1_not_verifiable"] = True
    row["tier1_not_verifiable_detail"] = (
        "policy-actions-read-only: policy references the created parameter "
        "but its encoded value is plan-time-unknown"
    )
    assert validate_result(row) == []


def test_tier1_not_verifiable_detail_without_the_flag_is_still_schema_valid():
    # tier1_not_verifiable_detail is optional/informational-only, not
    # schema-coupled to tier1_not_verifiable being true -- see its own
    # description ("never schema-enforced").
    row = copy.deepcopy(VALID_ROW)
    row["tier1_not_verifiable_detail"] = "some detail"
    assert validate_result(row) == []


def test_negative_token_count_is_rejected():
    row = copy.deepcopy(VALID_ROW)
    row["tokens_input"] = -1
    errors = validate_result(row)
    assert errors


def test_tokens_total_below_input_plus_output_is_rejected():
    row = copy.deepcopy(VALID_ROW)
    row["tokens_total"] = 500  # less than tokens_input(1000) + tokens_output(200)
    errors = validate_result(row)
    assert errors
    assert any("tokens_total" in e for e in errors)


def test_tokens_total_counting_cache_reads_twice_is_rejected():
    """tokens_input already holds the cache reads, so input + output + cached
    is the double count Amendment 65 removes (a real row read 2,682,017 where
    1,362,607 was right)."""
    row = copy.deepcopy(VALID_ROW)
    row["tokens_cached"] = 800
    row["tokens_total"] = 1000 + 200 + 800
    errors = validate_result(row)
    assert any("tokens_total" in e and "re-emit" in e for e in errors)


def test_tokens_total_equal_to_input_plus_output_with_cache_is_accepted():
    row = copy.deepcopy(VALID_ROW)
    row["tokens_cached"] = 800
    assert validate_result(row) == []


def test_tokens_cached_above_tokens_input_is_rejected():
    row = copy.deepcopy(VALID_ROW)
    row["tokens_cached"] = 1001
    errors = validate_result(row)
    assert any("tokens_cached" in e for e in errors)


def test_tokens_cached_equal_to_tokens_input_is_accepted():
    row = copy.deepcopy(VALID_ROW)
    row["tokens_cached"] = 1000
    assert validate_result(row) == []


def test_unknown_additional_property_is_rejected():
    row = copy.deepcopy(VALID_ROW)
    row["substrate"] = "real-aws"  # not in the schema's declared properties
    errors = validate_result(row)
    assert errors, "additionalProperties: false must reject undeclared fields"


def test_optional_fields_accepted_when_present():
    row = copy.deepcopy(VALID_ROW)
    row.update(
        {
            "scenario": "anchor",
            "task": "cdktn-smoke/anchor-write-file",
            "trial_id": "trial-0001",
            "job_id": "job-0001",
            "tokens_cached": 300,
            "cost_usd": 0.05,
            "n_llm_calls": 3,
            "wall_seconds": 12.5,
            "timestamp": "2026-08-06T00:00:00Z",
        }
    )
    assert validate_result(row) == []


_RUNNER = {
    "aws_bench_version": "1.0.0",
    "aws_bench_rev": "ee12faa4435a0da5dd8dcef0041642039edbc9c3",
    "harbor_version": "0.9.0",
}


@pytest.mark.parametrize(
    "runner",
    [
        _RUNNER,
        None,
        {**_RUNNER, "aws_bench_version": None, "aws_bench_rev": None},
    ],
    ids=["full", "null", "harbor-only"],
)
def test_runner_is_optional_and_nullable(runner):
    row = copy.deepcopy(VALID_ROW)
    row["runner"] = runner
    assert validate_result(row) == []


@pytest.mark.parametrize(
    "bad",
    [
        {**_RUNNER, "aws_bench_rev": "ee12faa"},
        {**_RUNNER, "harbor_version": ""},
        {k: v for k, v in _RUNNER.items() if k != "harbor_version"},
        {**_RUNNER, "cdktn_bench_version": "0.1.0"},
        "aws-bench 1.0.0",
    ],
    ids=["short-rev", "empty-version", "missing-key", "extra-key", "string"],
)
def test_malformed_runner_is_rejected(bad):
    row = copy.deepcopy(VALID_ROW)
    row["runner"] = bad
    assert validate_result(row) != []


def test_all_errors_collected_not_just_first():
    row = copy.deepcopy(VALID_ROW)
    del row["reward"]
    row["arm"] = "not-a-real-arm"
    errors = validate_result(row)
    assert len(errors) >= 2


class TestCli:
    def test_cli_accepts_valid_fixture(self, capsys):
        rc = main([str(EXAMPLE_PATH)])
        assert rc == 0
        out = capsys.readouterr().out
        assert "OK" in out

    def test_cli_rejects_invalid_row(self, tmp_path, capsys):
        row = copy.deepcopy(VALID_ROW)
        del row["reward"]
        bad_path = tmp_path / "bad-result.json"
        bad_path.write_text(json.dumps(row), encoding="utf-8")

        rc = main([str(bad_path)])
        assert rc == 1
        err = capsys.readouterr().err
        assert "FAIL" in err
        assert "reward" in err

    def test_cli_handles_ndjson(self, tmp_path):
        good = copy.deepcopy(VALID_ROW)
        also_good = copy.deepcopy(VALID_ROW)
        also_good["arm"] = "hcl-raw"
        ndjson_path = tmp_path / "results.ndjson"
        ndjson_path.write_text(
            "\n".join(json.dumps(r) for r in (good, also_good)) + "\n", encoding="utf-8"
        )

        rc = main([str(ndjson_path)])
        assert rc == 0

    def test_cli_handles_json_array(self, tmp_path):
        good = copy.deepcopy(VALID_ROW)
        bad = copy.deepcopy(VALID_ROW)
        del bad["censored"]
        array_path = tmp_path / "results.json"
        array_path.write_text(json.dumps([good, bad]), encoding="utf-8")

        rc = main([str(array_path)])
        assert rc == 1  # one of the two rows is invalid


# A row from an operator-supplied model endpoint (DECISIONS.md Amendment 74,
# the local-model comparison): labelled, limit recorded, never priced.
ENDPOINT_ROW = {
    **VALID_ROW,
    "model": "fam-35b:q8-5x200k",
    "custom_endpoint": True,
    "endpoint_label": "server-1.2.3/fam-35b/q8/5x204800",
    "context_limit_tokens": 204800,
    "max_prompt_tokens": 61234,
}


def test_endpoint_row_is_accepted():
    assert validate_result(ENDPOINT_ROW) == []


def test_endpoint_row_with_a_cost_is_rejected():
    errors = validate_result({**ENDPOINT_ROW, "cost_usd": 0.12})
    assert len(errors) == 1 and "cost_usd" in errors[0]


@pytest.mark.parametrize("missing", ["endpoint_label", "context_limit_tokens"])
def test_endpoint_row_without_its_configuration_is_rejected(missing):
    row = {k: v for k, v in ENDPOINT_ROW.items() if k != missing}
    errors = validate_result(row)
    assert len(errors) == 1 and missing in errors[0]


@pytest.mark.parametrize("field", ["endpoint_label", "context_limit_tokens", "max_prompt_tokens"])
def test_endpoint_field_on_a_first_party_row_is_rejected(field):
    errors = validate_result({**VALID_ROW, field: ENDPOINT_ROW[field]})
    assert len(errors) == 1 and field in errors[0]


@pytest.mark.parametrize(
    "override",
    [
        {"custom_endpoint": False},
        {"endpoint_label": "https://models.example.invalid/v1"},
        {"endpoint_label": "has space"},
        {"context_limit_tokens": 0},
    ],
)
def test_malformed_endpoint_fields_are_rejected(override):
    assert validate_result({**ENDPOINT_ROW, **override})
