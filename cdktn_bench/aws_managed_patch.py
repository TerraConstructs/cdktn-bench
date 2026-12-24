"""Teach aws-bench's AWS-managed filter the defaults AWS added after the
pre-setup baselines were captured, in-process.

``env cleanup`` reports every resource absent from an account's pre-setup
baseline as an orphan and, on any orphan, keeps the account's contamination
flag. A default AWS creates later in every account is absent from that
baseline, so cleanup fails closed on it forever. Each rule below matches only an
identifier that cannot be created or deleted from a shard account, so none can
hide a real orphan.

One seam: ``comparators.AWS_MANAGED_FILTERS``, the module global
``filter_aws_managed_resources`` reads per call. Held to that shape by
``cdktn_bench/tests/test_aws_managed_patch.py``.

Why, evidence and removal condition: docs/runner.md "AWS-managed filter patch".
"""

from __future__ import annotations

import os
import re
from collections.abc import Callable

from aws_bench.resource_management.verify import comparators

__all__ = ["RULES", "install"]

Predicate = Callable[[str, dict], bool]

# A GameLift hosting location is a Region or Local Zone name; a customer's must
# start ``custom-``. The lister has no CloudFormation type, so its output lands
# in the service's synthetic bucket beside builds, fleets and scripts, whose
# identifiers are ARNs or ``<kind>-<uuid>`` and never match.
_GAMELIFT_AWS_LOCATION = re.compile(r"^[a-z]{2}(-[a-z]+)+-\d+(-[a-z]{3}-\d+[a-z]?)?$")

# The account that owns the AWS-provided patch baselines in us-east-1.
_AWS_PATCH_BASELINE_OWNER = "075727635805"

# An organization's IAM Identity Center instance is listed in every member
# account and can be deleted from none of them. Its ARN carries no account, so
# the operator names it: comma-separated ARNs in this variable. Unset, every
# instance surfaces, an account-level one created in a shard included.
ORG_IDENTITY_CENTER_ENV = "CDKTN_BENCH_ORG_IDENTITY_CENTER_INSTANCES"


def _is_org_identity_center_instance(identifier: str) -> bool:
    named = os.environ.get(ORG_IDENTITY_CENTER_ENV, "")
    return identifier in {arn.strip() for arn in named.split(",") if arn.strip()}


#: Resource type -> predicate true for an AWS-owned identifier of that type.
RULES: dict[str, Predicate] = {
    "AWS::gamelift::*": lambda id, _: bool(_GAMELIFT_AWS_LOCATION.match(id)),
    # ``default`` and ``default.*`` user ids are reserved by ElastiCache.
    "AWS::ElastiCache::User": lambda id, _: id == "default" or id.startswith("default."),
    "AWS::ElastiCache::UserGroup": lambda id, _: id.startswith("default."),
    "AWS::SSM::PatchBaseline": lambda id, _: f":{_AWS_PATCH_BASELINE_OWNER}:patchbaseline/" in id,
    # An AWS-published standard has no account in its ARN.
    "AWS::SecurityHub::Standard": lambda id, _: bool(
        re.match(r"^arn:aws:securityhub:[a-z0-9-]*::standards/", id)
    ),
    "AWS::SSO::Instance": lambda id, _: _is_org_identity_center_instance(id),
}

_MARK = "_cdktn_aws_managed_rule"


def _either(upstream: Predicate | None, ours: Predicate) -> Predicate:
    def predicate(identifier: str, resource: dict) -> bool:
        return ours(identifier, resource) or bool(upstream and upstream(identifier, resource))

    setattr(predicate, _MARK, True)
    return predicate


def install() -> None:
    """Add every rule once, keeping any upstream predicate for the same type.
    Raises RuntimeError when the pinned package no longer has the registry, so a
    pin bump fails at start-up rather than running an unpatched cleanup."""
    registry = getattr(comparators, "AWS_MANAGED_FILTERS", None)
    if not isinstance(registry, dict):
        raise RuntimeError(
            "aws_bench comparators.AWS_MANAGED_FILTERS is no longer a dict; "
            "re-check cdktn_bench/aws_managed_patch.py against the pinned aws-bench"
        )
    for rtype, ours in RULES.items():
        current = registry.get(rtype)
        if getattr(current, _MARK, False):
            continue
        registry[rtype] = _either(current, ours)
