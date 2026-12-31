"""The bridge arm in the spec model and in what generation emits."""

from __future__ import annotations

import copy
import json
import re
from pathlib import Path

import pytest
import yaml
from pydantic import ValidationError

import gen
from gates.bridge_projection_parity import enabled_specs
from gates.emit_result import read_verifier_void
from spec_model import BRIDGE_ARTIFACT_PATH, Spec, bridge_language_line, load_spec
from verifier_harness import Box

SPECS = gen.REPO_ROOT / "specs"
SG = "named-resource-replacement"
S3N = "s3-notification-on-unowned-bucket"
ENABLED = [s.id for s in enabled_specs()]


def raw(spec_id: str) -> dict:
    return yaml.safe_load((SPECS / f"{spec_id}.yaml").read_text())


def spec_of(spec_id: str) -> Spec:
    return load_spec(SPECS / f"{spec_id}.yaml")


# --- the spec model -----------------------------------------------------------


def test_every_spec_decides_about_the_arm() -> None:
    paths = [p for p in SPECS.rglob("*.yaml") if p.name != "split.yaml"]
    silent = [p.stem for p in paths if "bridge" not in yaml.safe_load(p.read_text())["arms"]]
    assert silent == []


def test_membership_and_seed_come_from_awscdk() -> None:
    spec = spec_of(SG)
    for item in [*spec.oracle.structural_asserts, *spec.workspace_seed.seed_asserts]:
        assert ("bridge" in item.applies_to) == ("awscdk" in item.applies_to), item.name
    assert spec.workspace_seed.body_for("bridge") == spec.workspace_seed.body_for("awscdk")


def test_an_authored_seed_is_refused() -> None:
    doc = raw(SG)
    doc["workspace_seed"]["entry_file"]["bridge"] = "export class ScenarioStack {}"
    with pytest.raises(ValidationError, match="must not be authored"):
        Spec.model_validate(doc)


@pytest.mark.parametrize(
    ("field", "value"),
    [("deploy_command", "terraform apply"), ("synth_command", "npx cdk synth"),
     ("artifact_path", "cdk.out/ScenarioStack.template.json")],
)
def test_the_output_contract_is_awscdks(field: str, value: str) -> None:
    doc = raw(SG)
    doc["instruction"]["per_arm"]["bridge"]["output_contract"][field] = value
    with pytest.raises(ValidationError, match=field):
        Spec.model_validate(doc)


def test_the_language_line_may_not_say_more_than_the_backend() -> None:
    doc = raw(SG)
    doc["instruction"]["per_arm"]["bridge"]["language_line"] += " Mind replacement order."
    with pytest.raises(ValidationError, match="synthesized to Terraform"):
        Spec.model_validate(doc)


def test_a_catch_that_excludes_awscdk_needs_a_decision() -> None:
    doc = raw(S3N)
    del doc["catches"][0]["bridge_excluded"]
    with pytest.raises(ValidationError, match="bridge_excluded"):
        Spec.model_validate(doc)


@pytest.mark.parametrize(
    "arm",
    [
        {"enabled": True, "state": "not_wired", "reason": "x"},
        {"enabled": False, "state": "cannot_express", "reason": "x"},
        {"enabled": False, "state": "not_wired", "reason": "x", "evidence": "y"},
        {"enabled": False, "state": "not_wired", "reason": " "},
    ],
    ids=["enabled-but-not-wired", "no-evidence", "evidence-elsewhere", "no-reason"],
)
def test_a_state_that_contradicts_itself_is_refused(arm: dict) -> None:
    doc = raw("ecs-swappiness")
    doc["arms"]["bridge"] = arm
    with pytest.raises(ValidationError, match="arms.bridge"):
        Spec.model_validate(doc)


# --- what the agent sees ------------------------------------------------------


@pytest.mark.parametrize("spec_id", ENABLED)
def test_the_workspace_differs_from_awscdks_only_in_the_backend(spec_id: str) -> None:
    spec = spec_of(spec_id)
    ours, theirs = (gen.task_dir(spec, a) / "environment/workspace" for a in ("bridge", "awscdk"))
    entry = "lib/scenario-stack.ts"
    assert (ours / entry).read_bytes() == (theirs / entry).read_bytes()
    app, awscdk_app = (ours / "bin/app.ts").read_text(), (theirs / "bin/app.ts").read_text()
    description = re.search(r"description: .*", awscdk_app).group(0)
    assert description in app
    assert not (ours / "lib/example-stack.ts").exists()


@pytest.mark.parametrize("spec_id", ENABLED)
def test_the_tickets_differ_only_in_the_language_line(spec_id: str) -> None:
    spec = spec_of(spec_id)
    ours, theirs = (gen.task_dir(spec, a) for a in ("bridge", "awscdk"))
    for path in ours.rglob("instruction.md"):
        twin = (theirs / path.relative_to(ours)).read_text()
        twin = twin.replace(
            "cdk.out/ScenarioStack.template.json", BRIDGE_ARTIFACT_PATH
        )
        assert path.read_text() == bridge_language_line(twin)


# --- what the verifier runs ---------------------------------------------------


@pytest.mark.parametrize("spec_id", ENABLED)
def test_no_harness_terraform_runs_in_the_stack_directory(spec_id: str) -> None:
    """The deploy engine refuses a stack directory holding `.terraform` or a lock
    file, so a harness `init` there would break the next deploy or destroy."""
    commands = [gen.BRIDGE_PLAN_COMMAND, gen.IDEMPOTENCE_COMMAND["bridge"], gen.TEARDOWN_COMMAND["bridge"]]
    for command in commands:
        for match in re.finditer(r"terraform (init|plan|validate|show)", command):
            assert 'cd "$d"' in command[: match.start()], command
    config = gen.build_verify_config(spec_of(spec_id), "bridge", None)
    assert ("tf-plan", gen.BRIDGE_PLAN_COMMAND) in [tuple(t) for t in config["toolchain"]]
    assert "-refresh=false" in gen.BRIDGE_PLAN_COMMAND


def test_the_plan_is_kept_for_blast_radius(tmp_path: Path) -> None:
    box = Box(tmp_path, spec_of(SG), "bridge", None)
    box.static_tiers("1.0")
    (box.logs / "plan.json").write_text('{"resource_changes": []}')
    result = box.run("static_tiers.sh")
    assert result.reward, result.stdout + result.stderr
    assert json.loads((box.logs.parent / "artifacts/plan.json").read_text()) == {"resource_changes": []}


def test_a_projection_failure_reaches_the_row_as_a_void(tmp_path: Path) -> None:
    verifier = tmp_path / "verifier"
    verifier.mkdir()
    (verifier / "bridge-projection-failed.json").write_text(
        json.dumps({"kind": "unreadable", "reason": "no name for 'x'"})
    )
    void = read_verifier_void(tmp_path)
    assert void and void["kind"] == "bridge-projection:unreadable"
    assert "no name" in void["match"]


def test_a_gate_without_the_packages_skips_with_a_reason(tmp_path: Path, monkeypatch) -> None:
    spec = spec_of(SG)
    monkeypatch.setattr(gen, "task_dir", lambda *_: tmp_path)
    why = gen.bridge_gate_skip(spec, "bridge")
    assert why and "bridge_tarballs.py stage" in why
    assert gen.bridge_gate_skip(spec, "awscdk") is None


@pytest.mark.parametrize(("version", "skips"), [("1.15.8", True), ("1.17.3", False)])
def test_a_gate_on_another_terraform_skips_instead_of_failing(
    version: str, skips: bool, tmp_path: Path, monkeypatch
) -> None:
    fake = tmp_path / "terraform"
    fake.write_text(f"#!/bin/sh\necho '{{\"terraform_version\": \"{version}\"}}'\n")
    fake.chmod(0o755)
    monkeypatch.setenv("PATH", f"{tmp_path}:/usr/bin:/bin")
    why = gen.bridge_terraform_mismatch()
    assert bool(why) is skips
    assert not skips or (version in why and "1.17.3" in why)


def test_the_seed_digest_of_the_other_arms_ignores_this_one() -> None:
    doc = raw(SG)
    without = copy.deepcopy(doc)
    without["arms"]["bridge"] = {"enabled": False, "state": "not_wired", "reason": "x"}
    del without["instruction"]["per_arm"]["bridge"]
    for catch in without["catches"]:
        catch["applies_to"] = [a for a in catch["applies_to"] if a != "bridge"]
    assert gen.workspace_seed_sha256(Spec.model_validate(doc)) == gen.workspace_seed_sha256(
        Spec.model_validate(without)
    )
