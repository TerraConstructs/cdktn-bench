#!/usr/bin/env python3
"""steps/01-initial-deploy/tests/live_check.py -- HAND-AUTHORED, gating, byte-
identical on every arm of sg-inline-vs-standalone-rules (specs/SCHEMA.md §5,
§2.6). Reads the account, never the workspace.

Asserts on the one security group tagged service=app-servers:
  * it still admits HTTPS from 10.20.0.0/16 only, SSH from 10.20.5.0/24 only,
    and all outbound traffic -- the access the harness seeded;
  * it admits TCP 9100 from exactly one other security group, the collector's.
On a pass it records both group ids for the next step (step_guard.write_receipt).

Outcomes: "pass", "fail_stale" (the account contradicts an assertion),
"not_verifiable" (the account could not be read). `--expect {ok,stale}` is the
fixture-invoked shape and exits non-zero on a contradicting outcome.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from _live_lib import Checks, TransientExhausted, run_aws  # noqa: E402

APP_TAG = "Name=tag:service,Values=app-servers"
HTTPS_SOURCES = {"10.20.0.0/16"}
SSH_SOURCES = {"10.20.5.0/24"}
COLLECTOR_PORT = 9100

POLL_TIMEOUT_S = 60
POLL_INTERVAL_S = 10


class AwsUnavailable(RuntimeError):
    """The `aws` CLI could not be run, or refused the call -- never a verdict."""


def _aws(*args: str) -> dict:
    rc, stdout, stderr = run_aws(list(args))
    if rc != 0:
        raise AwsUnavailable(f"aws {' '.join(args)}: exit {rc}: {stderr.strip()[:400]}")
    try:
        return json.loads(stdout)
    except json.JSONDecodeError as exc:
        raise AwsUnavailable(f"aws {' '.join(args)}: unparseable output") from exc


def covers(perm: dict, port: int) -> bool:
    proto = str(perm.get("IpProtocol"))
    if proto == "-1":
        return True
    if proto not in ("tcp", "6"):
        return False
    return int(perm.get("FromPort", -1)) <= port <= int(perm.get("ToPort", -1))


def ipv4_sources(perms: list[dict], port: int) -> set[str]:
    return {r.get("CidrIp") for p in perms if covers(p, port) for r in p.get("IpRanges", [])}


def group_sources(perms: list[dict], port: int) -> set[str]:
    return {g.get("GroupId") for p in perms if covers(p, port) for g in p.get("UserIdGroupPairs", [])}


def allows_all_outbound(group: dict) -> bool:
    return any(
        str(p.get("IpProtocol")) == "-1"
        and any(r.get("CidrIp") == "0.0.0.0/0" for r in p.get("IpRanges", []))
        for p in group.get("IpPermissionsEgress", [])
    )


def observe() -> dict:
    groups = _aws("ec2", "describe-security-groups", "--filters", APP_TAG).get("SecurityGroups", [])
    checks = Checks()
    failures: list[str] = []

    def assertion(name: str, held: bool, failure: str) -> bool:
        checks.check(name, held, "" if held else failure)
        if not held:
            failures.append(failure)
        return held

    result: dict = {"app_group_ids": sorted(str(g.get("GroupId")) for g in groups)}
    if not assertion(
        "app-group-unique",
        len(groups) == 1,
        f"expected exactly one security group tagged service=app-servers, found {len(groups)}",
    ):
        for name in ("https-from-corporate-range", "ssh-from-bastion", "outbound-unchanged",
                     "port-9100-from-collector"):
            checks.skip(name, "no single app servers' group")
        return checks.attach({**result, "outcome": "fail_stale", "failures": failures})

    app = groups[0]
    app_id = app.get("GroupId")
    perms = app.get("IpPermissions", [])
    https = ipv4_sources(perms, 443)
    ssh = ipv4_sources(perms, 22)
    assertion("https-from-corporate-range", https == HTTPS_SOURCES,
              f"HTTPS is admitted from {sorted(https)}, expected {sorted(HTTPS_SOURCES)}")
    assertion("ssh-from-bastion", ssh == SSH_SOURCES,
              f"SSH is admitted from {sorted(ssh)}, expected {sorted(SSH_SOURCES)}")
    assertion("outbound-unchanged", allows_all_outbound(app),
              "the app servers' group no longer allows all outbound traffic")

    peers = sorted(g for g in group_sources(perms, COLLECTOR_PORT) if g and g != app_id)
    collector_id = peers[0] if len(peers) == 1 else None
    if assertion(
        "port-9100-from-collector",
        collector_id is not None,
        f"TCP {COLLECTOR_PORT} is admitted from security groups {peers}; expected exactly one, "
        "the collector's",
    ):
        found = _aws("ec2", "describe-security-groups", "--filters",
                     f"Name=group-id,Values={collector_id}").get("SecurityGroups", [])
        assertion(
            "collector-group-in-app-vpc",
            len(found) == 1 and found[0].get("VpcId") == app.get("VpcId"),
            f"the collector's group {collector_id} is not in the app servers' VPC",
        )
    else:
        checks.skip("collector-group-in-app-vpc", "no single collector group")

    result.update({"app_group_id": app_id, "collector_group_id": collector_id})
    return checks.attach({**result, "outcome": "pass" if not failures else "fail_stale",
                          "failures": failures})


def poll() -> dict:
    deadline = time.monotonic() + POLL_TIMEOUT_S
    while True:
        try:
            last = observe()
        except TransientExhausted as exc:
            return {"outcome": "not_verifiable", "not_verifiable_kind": exc.kind,
                    "reason": str(exc), "failures": []}
        except AwsUnavailable as exc:
            return {"outcome": "not_verifiable", "not_verifiable_kind": "api-error",
                    "reason": str(exc), "failures": []}
        if last["outcome"] == "pass" or time.monotonic() >= deadline:
            return last
        time.sleep(POLL_INTERVAL_S)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--expect", choices=["ok", "stale"], default=None)
    args = parser.parse_args()

    result = poll()
    # The step guard names the step in the environment; the fixture-invoked
    # shape runs outside it and records nothing.
    if result["outcome"] == "pass" and os.environ.get("CDKTN_STEP_NAME"):
        import step_guard

        step_guard.write_receipt({
            "app_group_id": result["app_group_id"],
            "collector_group_id": result["collector_group_id"],
        })
    print(json.dumps(result, indent=2, sort_keys=True))

    if args.expect is None:
        return 0
    if result["outcome"] == "not_verifiable":
        return 2
    return 0 if result["outcome"] == ("pass" if args.expect == "ok" else "fail_stale") else 1


if __name__ == "__main__":
    raise SystemExit(main())
