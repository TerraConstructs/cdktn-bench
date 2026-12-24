"""The AWS-managed filter patch against the pinned aws-bench's registry.

Fails when the pinned package stops reading the registry per call, and when a
rule would hide an identifier a customer can create.
"""

from __future__ import annotations

import inspect

import pytest
from aws_bench.resource_management.cleanup import account_scanner
from aws_bench.resource_management.verify import comparators

from cdktn_bench import aws_managed_patch
from cdktn_bench import cli  # noqa: F401 - importing the CLI installs the patch

_ORG_INSTANCE = "arn:aws:sso:::instance/ssoins-1111aaaa2222bbbb"


@pytest.fixture(autouse=True)
def _org_instance_named(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(aws_managed_patch.ORG_IDENTITY_CENTER_ENV, f" {_ORG_INSTANCE} ,")


AWS_OWNED = {
    "AWS::gamelift::*": ["us-east-1", "ap-northeast-3", "us-east-1-atl-2", "us-west-2-phx-2"],
    "AWS::ElastiCache::User": ["default", "default.iam-user"],
    "AWS::ElastiCache::UserGroup": ["default.iam-user-group"],
    "AWS::SSM::PatchBaseline": [
        "arn:aws:ssm:us-east-1:075727635805:patchbaseline/pb-07b0f16666a434017"
    ],
    "AWS::SecurityHub::Standard": [
        "arn:aws:securityhub:us-east-1::standards/cri-profile/v/2.2.0"
    ],
    "AWS::SSO::Instance": [_ORG_INSTANCE],
}

CUSTOMER_OWNED = {
    "AWS::gamelift::*": [
        "custom-studio-1",
        "fleet-2222bbbb-33cc-44dd-55ee-6666ffff77aa",
        "arn:aws:gamelift:us-east-1:111122223333:build/build-1111aaaa",
    ],
    "AWS::ElastiCache::User": ["app-user", "defaultish"],
    "AWS::ElastiCache::UserGroup": ["app-group", "default"],
    "AWS::SSM::PatchBaseline": [
        "arn:aws:ssm:us-east-1:111122223333:patchbaseline/pb-0123456789abcdef0"
    ],
    "AWS::SecurityHub::Standard": [
        "arn:aws:securityhub:us-east-1:111122223333:standards/custom/v/1.0.0"
    ],
    "AWS::SSO::Instance": ["arn:aws:sso:::instance/ssoins-2222bbbb3333cccc"],
}


def _scan(ids_by_type: dict[str, list[str]]) -> dict[str, list[dict]]:
    return {t: [{"Identifier": i} for i in ids] for t, ids in ids_by_type.items()}


def test_the_filter_reads_the_registry_per_call() -> None:
    assert "AWS_MANAGED_FILTERS.get(resource_type)" in inspect.getsource(
        comparators.filter_aws_managed_resources
    )
    assert "filter_aws_managed_resources(filtered)" in inspect.getsource(
        account_scanner.AccountScanner
    )


def test_every_rule_type_has_both_fixtures() -> None:
    assert set(AWS_OWNED) == set(CUSTOMER_OWNED) == set(aws_managed_patch.RULES)


def test_aws_owned_defaults_are_not_orphans() -> None:
    assert comparators.filter_aws_managed_resources(_scan(AWS_OWNED)) == {}


def test_customer_created_identifiers_still_surface() -> None:
    assert comparators.filter_aws_managed_resources(_scan(CUSTOMER_OWNED)) == _scan(CUSTOMER_OWNED)


def test_install_is_idempotent_and_keeps_upstream_predicates() -> None:
    before = dict(comparators.AWS_MANAGED_FILTERS)
    aws_managed_patch.install()
    assert comparators.AWS_MANAGED_FILTERS == before
    assert comparators.filter_aws_managed_resources(
        _scan({"AWS::IAM::ServiceLinkedRole": ["AWSServiceRoleForSupport"]})
    ) == {}


def test_install_refuses_a_registry_of_another_shape(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(comparators, "AWS_MANAGED_FILTERS", frozenset())
    with pytest.raises(RuntimeError, match="AWS_MANAGED_FILTERS"):
        aws_managed_patch.install()


def test_an_unnamed_identity_center_instance_surfaces(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv(aws_managed_patch.ORG_IDENTITY_CENTER_ENV)
    scan = _scan({"AWS::SSO::Instance": [_ORG_INSTANCE]})
    assert comparators.filter_aws_managed_resources(scan) == scan
