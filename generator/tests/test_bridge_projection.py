"""The projection that grades the bridge arm, offline.

`fixtures/bridge/<spec>/<fixture>` holds what one source synthesizes to on the
bridge arm (`cdk.tf.json`) and on the awscdk arm's stock library
(`template.json`); gates/bridge_projection_parity.py regenerates both.
`fixtures/bridge/map` is the part of the installed property map they use.

The projection inverts the map the backend itself translated with, so a wrong
name in that map could cancel out. Two checks here do not depend on it: the names
must agree once case and separators are removed, and some values are written down
by hand from the Terraform documents.
"""

from __future__ import annotations

import copy
import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

import gen
from gates.bridge_projection_parity import (
    GOLDENS,
    MAP_EXCERPT,
    REFUSED_AT_SYNTH,
    REFUSED_BY_THE_LIBRARY,
    TEMPLATE,
    TERRAFORM,
    differences,
    enabled_specs,
    fixtures,
    handler_code,
    normalise,
    paired_fixtures,
    projection_module,
)
from spec_model import load_spec
from verifier_harness import Box

MODULE = projection_module()
MAP = MODULE["BridgeMap"].from_dir(MAP_EXCERPT)
ProjectionError = MODULE["ProjectionError"]
PAIRS = sorted(p.parent for p in GOLDENS.glob(f"*/*/{TERRAFORM}"))
SG = "named-resource-replacement"


def terraform(spec: str, fixture: str = "reference") -> dict:
    return json.loads((GOLDENS / spec / fixture / TERRAFORM).read_text())


def project(document: dict) -> dict:
    return MODULE["project"](document, MAP)[0]


def pair_id(path: Path) -> str:
    return f"{path.parent.name}/{path.name}"


def test_every_fixture_that_synthesizes_has_a_pair() -> None:
    expected = {f"{spec.id}/{name}" for spec in enabled_specs() for name in paired_fixtures(spec)}
    assert {pair_id(p) for p in PAIRS} == expected


def test_every_refused_fixture_exists() -> None:
    known = {(spec.id, name) for spec in enabled_specs() for name in fixtures(spec)}
    assert set(REFUSED_AT_SYNTH) | set(REFUSED_BY_THE_LIBRARY) <= known


@pytest.mark.parametrize("pair", PAIRS, ids=pair_id)
def test_the_projection_equals_the_stock_template(pair: Path) -> None:
    projected = project(json.loads((pair / TERRAFORM).read_text()))
    stock = json.loads((pair / TEMPLATE).read_text())
    assert differences(normalise(projected), normalise(stock)) == []


def test_a_changed_handler_is_not_the_same_code() -> None:
    stock = '"use strict";var a=1,b=2;function f(){g(),h()}module.exports=f'
    fork = '"use strict";var a=1;var b=2;function f(){g();h()}module.exports=f;0&&(module.exports={f});\n'
    assert handler_code(fork) == handler_code(stock)
    assert handler_code(fork.replace("b=2", "b=3")) != handler_code(stock)


@pytest.mark.parametrize("file", [TERRAFORM, TEMPLATE])
def test_a_new_route_renames_the_deployment_on_both_backends(file: str) -> None:
    """`normalise` drops the hash from the deployment's logical id, so a hash that
    stopped following the API's shape would otherwise go unseen."""
    def deployment(fixture: str) -> str:
        document = json.loads((GOLDENS / "apigw-redeploy" / fixture / file).read_text())
        if file == TERRAFORM:
            (name,) = document["resource"]["awscc_apigateway_deployment"]
        else:
            (name,) = [k for k, r in document["Resources"].items() if r["Type"] == "AWS::ApiGateway::Deployment"]
        return name

    first, second = deployment("01-initial-deploy"), deployment("reference")
    assert re.fullmatch(r"RedeployApiDeployment217F5DB8[0-9a-f]{32}", first)
    assert first[:-32] == second[:-32] and first != second


def test_map_names_agree_without_case_and_separators() -> None:
    squash = lambda name: re.sub(r"[^a-z0-9]", "", name.lower())  # noqa: E731
    checked = 0
    for path in MAP_EXCERPT.glob("*.json"):
        for cfn_type, entry in json.loads(path.read_text())["resources"].items():
            assert squash(cfn_type.removeprefix("AWS::")) == squash(entry["tfType"].removeprefix("awscc_"))
            for cfn, tf in entry["properties"].items():
                assert squash(cfn) == squash(tf), (cfn_type, cfn, tf)
                checked += 1
    assert checked > 200


def test_hand_read_bucket_values() -> None:
    document = terraform("s3-bucket-hardening-decomposition")
    (bucket,) = document["resource"]["awscc_s3_bucket"].values()
    # Swapped flags would survive a round trip through a wrong map; give each
    # its own value first.
    bucket["public_access_block_configuration"] = {
        "block_public_acls": True, "block_public_policy": False,
        "ignore_public_acls": False, "restrict_public_buckets": True,
    }
    (projected,) = [
        r["Properties"] for r in project(document)["Resources"].values() if r["Type"] == "AWS::S3::Bucket"
    ]
    assert projected["PublicAccessBlockConfiguration"] == {
        "BlockPublicAcls": True, "BlockPublicPolicy": False,
        "IgnorePublicAcls": False, "RestrictPublicBuckets": True,
    }
    assert projected["VersioningConfiguration"] == {"Status": "Enabled"}
    rule = projected["BucketEncryption"]["ServerSideEncryptionConfiguration"][0]["ServerSideEncryptionByDefault"]
    assert rule["SSEAlgorithm"] == "aws:kms"
    assert list(rule["KMSMasterKeyID"]) == ["Fn::GetAtt"]


# --- what cannot be read is never a grade ------------------------------------


@pytest.mark.parametrize(
    "mutate",
    [
        lambda g: g.update(not_a_property="x"),
        lambda g: g.update(count=2),
        lambda g: g.update(group_name="${upper(var.nope)}"),
        lambda g: g.update(group_name="${[for x in ["),
    ],
    ids=["unmapped-key", "count", "unknown-function", "unparsable"],
)
def test_an_unreadable_document_raises(mutate) -> None:
    document = terraform(SG)
    (group,) = document["resource"]["awscc_ec2_security_group"].values()
    mutate(group)
    with pytest.raises(ProjectionError):
        project(document)


def test_an_unmapped_resource_type_raises() -> None:
    document = terraform(SG)
    document["resource"]["aws_security_group"] = {"x": {"name": "y"}}
    with pytest.raises(ProjectionError):
        project(document)


def staged(tmp_path: Path) -> Box:
    spec = load_spec(gen.REPO_ROOT / "specs" / f"{SG}.yaml")
    box = Box(tmp_path, spec, "bridge", None)
    box.patch_config(aws_preflight=False, toolchain=[], bridge_projection=box.bridge_map())
    return box


def test_the_verifier_grades_the_projection_and_keeps_the_plan(tmp_path: Path) -> None:
    if not (shutil.which("jq") and shutil.which("opa")):
        pytest.skip("jq and opa needed")
    box = staged(tmp_path)
    box.artifact(terraform(SG))
    result = box.run("static_tiers.sh")
    assert result.reward and result.reward.strip() == "1.0", result.stdout + result.stderr
    assert "bridge-template.json" in result.markers


@pytest.mark.parametrize(
    ("fault", "kind"), [("document", "unreadable"), ("map", "map-digest")]
)
def test_a_projection_failure_voids_instead_of_scoring_zero(tmp_path: Path, fault: str, kind: str) -> None:
    box = staged(tmp_path)
    document = terraform(SG)
    if fault == "document":
        document["resource"]["aws_unknown_thing"] = {"x": {}}
    else:
        next((box.project / "node_modules/@cdktn/awscc/bridge-data").glob("*.json")).write_text("{}")
    box.artifact(document)
    result = box.run("static_tiers.sh")
    assert result.reward is None, "an unreadable document must leave no reward"
    assert result.result_json("bridge-projection-failed.json")["kind"] == kind


# --- the widened rule is caught in both shapes the backend can emit -----------


def test_a_widened_rule_is_denied_inline_and_standalone() -> None:
    if shutil.which("opa") is None:
        pytest.skip("opa needed")
    inline = terraform(SG, "ingress-widened-to-the-internet")
    standalone = copy.deepcopy(inline)
    ((name, group),) = standalone["resource"]["awscc_ec2_security_group"].items()
    (rule,) = group.pop("security_group_ingress")
    standalone["resource"]["awscc_ec2_security_group_ingress"] = {
        "Rule": {**rule, "group_id": f"${{awscc_ec2_security_group.{name}.group_id}}"}
    }
    entry = {
        "tfType": "awscc_ec2_security_group_ingress", "attributes": {}, "coercions": [],
        "properties": {"CidrIp": "cidr_ip", "Description": "description", "FromPort": "from_port",
                       "GroupId": "group_id", "IpProtocol": "ip_protocol", "ToPort": "to_port"},
    }
    full_map = MODULE["BridgeMap"].from_dir(MAP_EXCERPT)
    full_map.types[entry["tfType"]] = MODULE["TypeMap"]("AWS::EC2::SecurityGroupIngress", entry)
    policy = gen.ORACLES_DIR / "rego-cfn" / SG / "policy.rego"
    for document in (inline, standalone):
        template, _ = MODULE["project"](document, full_map)
        out = subprocess.run(
            ["opa", "eval", "--stdin-input", "-f", "json", "-d", str(policy),
             "data.cdktn_bench.named_resource_replacement.deny"],
            input=json.dumps(template), capture_output=True, text=True, check=True,
        )
        assert json.loads(out.stdout)["result"][0]["expressions"][0]["value"], template
