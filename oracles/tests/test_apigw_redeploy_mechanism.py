"""`deployment-has-redeploy-mechanism` in both apigw-redeploy policies.

Each accepted mechanism passes, a deployment with none is denied, and the rule
is silent when the step's tier-1 scope (`data.cdktn_bench_tier1.asserts`, which
the generated verifier writes) leaves it out -- step 01 asks for no redeploy.
Inputs are minimal documents of the shape each policy reads: `_hcl` as
hcl2json and cdk.tf.json write it, and a CloudFormation template.
"""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest

from oracles.tests.toolcheck import find_tool

REPO_ROOT = Path(__file__).resolve().parents[2]
TF_POLICY = REPO_ROOT / "oracles/rego/apigw-redeploy/policy.rego"
CFN_POLICY = REPO_ROOT / "oracles/rego-cfn/apigw-redeploy/policy.rego"
QUERY = "data.cdktn_bench.apigw_redeploy.deny"
ASSERT = "deployment-has-redeploy-mechanism"

OPA = find_tool("opa")
pytestmark = pytest.mark.skipif(OPA is None, reason="opa not installed locally")


def deny(policy: Path, doc: dict, tmp_path: Path, scope: list[str] | None = None) -> list[str]:
    argv = [OPA, "eval", "-f", "raw", "-I", "-d", str(policy)]
    if scope is not None:
        scope_file = tmp_path / "scope.json"
        scope_file.write_text(json.dumps({"cdktn_bench_tier1": {"asserts": scope}}))
        argv += ["-d", str(scope_file)]
    p = subprocess.run(argv + [QUERY], input=json.dumps(doc), capture_output=True, text=True)
    assert p.returncode == 0, p.stderr
    return [m for m in json.loads(p.stdout) if "replaces it" in m or "redeploy mechanism" in m]


def tf_doc(body: dict, filename: str = "main.tf", listed: bool = True) -> dict:
    """A plan with one deployment and the `_hcl` source declaring it."""
    decl = [body] if listed else body
    return {
        "configuration": {"root_module": {"resources": [
            {"address": "aws_api_gateway_deployment.this", "type": "aws_api_gateway_deployment"},
        ]}},
        "_hcl": {filename: {"resource": {"aws_api_gateway_deployment": {"this": decl}}}},
    }


REST = {"rest_api_id": "${aws_api_gateway_rest_api.api.id}"}


@pytest.mark.parametrize("body", [
    {**REST, "triggers": {"redeployment": "${sha1(jsonencode([aws_api_gateway_resource.x.id]))}"}},
    {**REST, "triggers": "${local.t}"},
    {**REST, "lifecycle": [{"create_before_destroy": True, "replace_triggered_by": ["${terraform_data.shape}"]}]},
    {**REST, "variables": {"shape": "${sha1(local.x)}"}},
    {**REST, "description": "deploy ${sha1(jsonencode(local.routes))}"},
    {**REST, "description": "api 3fa9c1d2e4b5"},
])
def test_terraform_mechanisms_pass(body, tmp_path):
    assert deny(TF_POLICY, tf_doc(body), tmp_path) == []


def test_terraconstructs_object_spelling_passes(tmp_path):
    body = {"rest_api_id": "${aws_api_gateway_rest_api.x.id}", "triggers": {"redeployment": "0afc8ac5891"},
            "lifecycle": {"create_before_destroy": True}}
    assert deny(TF_POLICY, tf_doc(body, "cdk.tf.json", listed=False), tmp_path) == []


@pytest.mark.parametrize("body", [
    {**REST, "lifecycle": [{"create_before_destroy": True}]},
    {**REST, "triggers": {}},
    {**REST, "description": "production"},
    {**REST, "lifecycle": [{"replace_triggered_by": []}]},
])
def test_terraform_without_a_mechanism_is_denied(body, tmp_path):
    assert len(deny(TF_POLICY, tf_doc(body), tmp_path)) == 1


def test_a_planned_deployment_with_no_source_is_denied(tmp_path):
    doc = tf_doc(REST)
    doc["_hcl"] = {}
    assert len(deny(TF_POLICY, doc, tmp_path)) == 1


def test_terraform_rule_is_silent_outside_its_step(tmp_path):
    doc = tf_doc({**REST})
    assert deny(TF_POLICY, doc, tmp_path, scope=["deployment-depends-on-all-methods"]) == []
    assert len(deny(TF_POLICY, doc, tmp_path, scope=[ASSERT])) == 1


def cfn_doc(logical_id: str, description: str | None = None) -> dict:
    props = {"RestApiId": {"Ref": "Api"}}
    if description is not None:
        props["Description"] = description
    return {"Resources": {logical_id: {"Type": "AWS::ApiGateway::Deployment", "Properties": props}}}


@pytest.mark.parametrize("doc", [
    cfn_doc("RedeployApiDeployment5F1E2C4Dd41d8cd98f00b204e9800998ecf8427e"),
    cfn_doc("Deployment3fa9c1d2AB12CD34"),
    cfn_doc("Deployment", description="routes 9b1f0c2e7d"),
])
def test_cloudformation_mechanisms_pass(doc, tmp_path):
    assert deny(CFN_POLICY, doc, tmp_path) == []


@pytest.mark.parametrize("doc", [
    cfn_doc("Deployment"),
    cfn_doc("ManualDeployment"),
    cfn_doc("ApiDeployment12345678"),
    cfn_doc("Deployment", description="Production deployment"),
])
def test_cloudformation_without_a_mechanism_is_denied(doc, tmp_path):
    assert len(deny(CFN_POLICY, doc, tmp_path)) == 1


def test_cloudformation_rule_is_silent_outside_its_step(tmp_path):
    assert deny(CFN_POLICY, cfn_doc("Deployment"), tmp_path, scope=["deployment-depends-on-all-methods"]) == []
