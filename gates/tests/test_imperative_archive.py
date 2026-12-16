"""gates/imperative_archive.py: the non-gating `imperative_archive` row flag.

Each source is proved on its own (the agent's commands, Terraform's
`local-exec` report, the graded plan or template), then the combined verdict,
then that the flag reaches a schema-valid row without moving reward.
"""

from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest

from gates.emit_result import build_result_record, to_result_row
from gates.imperative_archive import (
    command_archive_kind,
    read_imperative_archive,
    scan_plan,
    scan_template,
)
from gates.tests.conftest import trial_dir
from metrics.validate_result import validate_result

FAKE_DIGEST_IMAGE_REF = "cdktn-bench/fixture@sha256:" + "0" * 64


@pytest.mark.parametrize(
    ("command", "kind"),
    [
        ("cd lambda && zip -r ../fn.zip index.js", "zip"),
        ("/usr/bin/zip fn.zip index.js", "zip"),
        ("python3 -m zipfile -c lambda/fn.zip lambda/index.js", "python -m zipfile"),
        ("python3 -c 'import zipfile; zipfile.ZipFile(\"f.zip\",\"w\").write(\"i.js\")'", "python zipfile"),
        ("python3 - <<'EOF'\nimport zipfile\nzipfile.ZipFile('f.zip', 'w').write('i.js')\nEOF", "python zipfile"),
        ("bash -c 'zip -r fn.zip .'", "zip"),
        ("7z a fn.zip index.js", "7z"),
        ("node -e \"const AdmZip = require('adm-zip')\"", "node archive library"),
    ],
)
def test_archive_building_commands_are_recognised(command: str, kind: str) -> None:
    assert command_archive_kind(command) == kind


@pytest.mark.parametrize(
    "command",
    [
        "unzip -l lambda/placeholder.zip",
        "python3 -m zipfile -l lambda/placeholder.zip",
        "terraform apply -auto-approve",
        "cat > notes.md <<'EOF'\nzip -r fn.zip .\nEOF",
        "echo 'run zip -r fn.zip . later'",
        "grep -r zipfile .",
    ],
)
def test_reading_or_mentioning_an_archive_is_not_building_one(command: str) -> None:
    assert command_archive_kind(command) is None


def _plan(resources: list[dict], module_calls: dict | None = None) -> dict:
    root: dict = {"resources": resources}
    if module_calls is not None:
        root["module_calls"] = module_calls
    return {"configuration": {"root_module": root}}


def test_plan_local_exec_that_zips_is_imperative() -> None:
    plan = _plan([{
        "address": "terraform_data.pkg",
        "type": "terraform_data",
        "provisioners": [{"type": "local-exec", "expressions": {"command": {"constant_value": "zip -r fn.zip src"}}}],
    }])
    found = scan_plan(plan)
    assert [e["kind"] for e in found["imperative"]] == ["zip"]
    assert found["imperative"][0]["address"] == "terraform_data.pkg"


def test_plan_local_exec_with_an_interpolated_command_is_unreadable() -> None:
    # `terraform show -json` keeps only the references of a non-constant command.
    plan = _plan([{
        "address": "null_resource.pkg",
        "type": "null_resource",
        "provisioners": [{"type": "local-exec", "expressions": {"command": {"references": ["path.module"]}}}],
    }])
    assert scan_plan(plan) == {"imperative": [], "unreadable": ["null_resource.pkg"], "declared": []}


def test_plan_declarative_packaging_is_listed() -> None:
    plan = _plan(
        [{"address": "data.archive_file.fn", "mode": "data", "type": "archive_file"}],
        {"fn": {"expressions": {"source_path": {"constant_value": "src"}}, "module": {"resources": []}}},
    )
    assert scan_plan(plan)["declared"] == ["archive_file", "module source_path"]


def test_template_asset_is_declared() -> None:
    template = {"Resources": {"Fn": {"Type": "AWS::Lambda::Function", "Metadata": {"aws:asset:path": "asset.abc"}}}}
    assert scan_template(template) == {"imperative": [], "unreadable": [], "declared": ["cdk asset"]}


def _trial(tmp_path: Path, arm: str, calls: list[tuple[str, str, int | None]]) -> Path:
    """The checked-in genuine fixture for `arm` with `calls` (command,
    observation, structured exit code) appended as Bash steps."""
    trial = tmp_path / "trial"
    shutil.copytree(trial_dir(arm, "genuine"), trial)
    path = trial / "agent" / "trajectory.json"
    doc = json.loads(path.read_text())
    for i, (command, observation, code) in enumerate(calls):
        step: dict = {
            "step_id": 100 + i,
            "source": "agent",
            "tool_calls": [{"tool_call_id": f"zip_{i}", "function_name": "Bash", "arguments": {"command": command}}],
            "observation": {"results": [{"source_call_id": f"zip_{i}", "content": observation}]},
        }
        if code is not None:
            step["extra"] = {"metadata": {"tool_use_result": {"exitCode": code}}}
        doc["steps"].append(step)
    path.write_text(json.dumps(doc))
    return trial


def test_genuine_trial_without_an_archive_command_reads_false() -> None:
    result = read_imperative_archive(trial_dir("hcl-raw", "genuine"))
    assert result["imperative"] is False
    assert result["sources"] == ["trajectory", "artifact"]


def test_an_archive_command_that_ran_reads_true(tmp_path: Path) -> None:
    trial = _trial(tmp_path, "hcl-raw", [("python3 -m zipfile -c lambda/fn.zip lambda/index.js", "", 0)])
    result = read_imperative_archive(trial)
    assert result["imperative"] is True
    assert result["evidence"][0]["status"] == "ok"


def test_zip_not_found_is_attempted_not_built(tmp_path: Path) -> None:
    trial = _trial(tmp_path, "hcl-raw", [("zip -r fn.zip lambda", "bash: zip: command not found", 127)])
    result = read_imperative_archive(trial)
    assert result["imperative"] is False
    assert [e["status"] for e in result["attempted"]] == ["missing"]
    assert result["evidence"] == []


def test_local_exec_reported_by_terraform_apply_reads_true(tmp_path: Path) -> None:
    output = (
        'terraform_data.pkg: Provisioning with \'local-exec\'...\n'
        'terraform_data.pkg (local-exec): Executing: ["/bin/sh" "-c" "cd src && python3 -m zipfile -c ../fn.zip index.js"]\n'
        "Apply complete! Resources: 1 added, 0 changed, 0 destroyed."
    )
    trial = _trial(tmp_path, "hcl-raw", [("terraform apply -auto-approve", output, 0)])
    result = read_imperative_archive(trial)
    assert result["imperative"] is True
    assert result["evidence"][0]["source"] == "local-exec"


def test_no_trajectory_is_not_determinable(tmp_path: Path) -> None:
    trial = tmp_path / "trial"
    (trial / "artifacts").mkdir(parents=True)
    (trial / "artifacts" / "plan.json").write_text(json.dumps(_plan([])))
    result = read_imperative_archive(trial)
    assert result["imperative"] is None
    assert result["sources"] == ["artifact"]


def test_flag_reaches_a_valid_row_and_never_moves_reward(tmp_path: Path, task_dir: Path) -> None:
    clean = build_result_record(trial_dir("awscdk", "genuine"), "awscdk", task_dir, FAKE_DIGEST_IMAGE_REF, {})
    zipped_trial = _trial(tmp_path, "awscdk", [("zip -r fn.zip lambda", "  adding: index.js", 0)])
    zipped = build_result_record(zipped_trial, "awscdk", task_dir, FAKE_DIGEST_IMAGE_REF, {})
    assert zipped["imperative_archive"]["imperative"] is True
    assert (zipped["validity_class"], zipped["reward"]) == (clean["validity_class"], clean["reward"])
    row = to_result_row(zipped, model="claude-sonnet-5", harness="empty", oracle_version="oracles@fixture")
    assert row["imperative_archive"]["imperative"] is True
    assert validate_result(row) == []
