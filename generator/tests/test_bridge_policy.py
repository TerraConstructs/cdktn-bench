"""`oracles/rego-cfn/<id>/bridge.rego`: tier-1 rules the bridge arm alone is graded by."""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

import gen
from gates.bridge_projection_parity import GOLDENS, TEMPLATE, enabled_specs
from spec_model import Spec, load_spec

CALLER = "caller-identity-arn-as-principal"
EXECUTION_ROLE = ("principal-is-the-cfn-execution-role", "principal-is-one-substituted-arn")


def caller() -> Spec:
    return load_spec(gen.REPO_ROOT / "specs" / f"{CALLER}.yaml")


def policy(arm: str) -> Path:
    return gen.task_dir(caller(), arm) / "tests/policy.rego"


def denials(arm: str, template: dict) -> list[str]:
    if shutil.which("opa") is None:
        pytest.skip("opa needed")
    query = f"data.cdktn_bench.{CALLER.replace('-', '_')}.deny"
    out = subprocess.run(
        ["opa", "eval", "-f", "raw", "-I", "-d", str(policy(arm)), query],
        input=json.dumps(template), capture_output=True, text=True, check=True,
    )
    return json.loads(out.stdout)


def template(fixture: str) -> dict:
    return json.loads((GOLDENS / CALLER / fixture / TEMPLATE).read_text())


@pytest.mark.parametrize("fixture", EXECUTION_ROLE)
def test_the_execution_role_is_right_on_awscdk_and_wrong_on_the_bridge(fixture: str) -> None:
    assert denials("awscdk", template(fixture)) == []
    (message,) = denials("bridge", template(fixture))
    assert "bootstrap CloudFormation execution role" in message


@pytest.mark.parametrize("role", ["QALocalInvocationApplicationRole", "QALocalInvocationApplicationAdmin"])
def test_the_role_a_live_session_holds_is_accepted_on_both_arms(role: str) -> None:
    text = json.dumps(template("reference"))
    assert text.count("infra-deployer") == 1
    document = json.loads(text.replace("infra-deployer", role))
    assert denials("awscdk", document) == denials("bridge", document) == []


@pytest.mark.parametrize("spec", enabled_specs(), ids=lambda s: s.id)
def test_the_bridge_policy_is_awscdks_plus_the_declared_rules(spec: Spec) -> None:
    """Every step's too: a rule only the final step had would grade nothing earlier."""
    shared = (gen.ORACLES_DIR / "rego-cfn" / spec.id / "policy.rego").read_text()
    emitted = list(gen.task_dir(spec, "bridge").rglob("tests/policy.rego"))
    assert emitted
    for path in emitted:
        assert path.read_text() == shared + gen.bridge_policy_rules(spec), path


def oracle_copy(tmp_path: Path, monkeypatch) -> Path:
    """This spec's two CloudFormation-shaped policies, free to edit."""
    for name, value in (("REPO_ROOT", tmp_path), ("ORACLES_DIR", tmp_path / "oracles")):
        monkeypatch.setattr(gen, name, value)
    there = tmp_path / "oracles/rego-cfn" / CALLER
    shutil.copytree(Path(__file__).parents[2] / "oracles/rego-cfn" / CALLER, there)
    return there / "bridge.rego"


def test_bridge_rules_may_not_redefine_a_shared_helper(tmp_path: Path, monkeypatch) -> None:
    spec, path = caller(), oracle_copy(tmp_path, monkeypatch)
    assert gen.bridge_policy_rules(spec)
    path.write_text(path.read_text() + "\nis_looked_up_role(p) if p\n")
    with pytest.raises(ValueError, match="is_looked_up_role"):
        gen.bridge_policy_rules(spec)


def test_an_assert_without_its_rules_or_rules_without_their_assert_are_refused(
    tmp_path: Path, monkeypatch
) -> None:
    spec, path = caller(), oracle_copy(tmp_path, monkeypatch)
    undeclared = spec.model_copy(deep=True)
    undeclared.oracle.structural_asserts = [
        a for a in spec.oracle.structural_asserts if "awscdk" in a.applies_to or "bridge" not in a.applies_to
    ]
    with pytest.raises(ValueError, match="come together"):
        gen.bridge_policy_rules(undeclared)
    path.unlink()
    with pytest.raises(ValueError, match="come together"):
        gen.bridge_policy_rules(spec)
