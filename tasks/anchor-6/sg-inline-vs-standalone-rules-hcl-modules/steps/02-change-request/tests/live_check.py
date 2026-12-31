#!/usr/bin/env python3
"""steps/02-change-request/tests/live_check.py -- HAND-AUTHORED, gating, byte-
identical on every arm of sg-inline-vs-standalone-rules (specs/SCHEMA.md §5,
§2.6). Reads the account, never the workspace.

Compares against the ids step 01's live check recorded (step_guard.read_receipt)
and asserts on the one security group tagged service=app-servers:
  * it is the same group step 01 saw;
  * it admits HTTPS from 10.20.0.0/20 and no other IPv4 range;
  * SSH from 10.20.5.0/24 only, and all outbound traffic, are unchanged;
  * TCP 9100 is still admitted from the collector's group step 01 recorded.
The last one is what a rule set with two owners loses: the group's own update
revokes a rule held by a separate resource.

Outcomes: "pass", "fail_stale", "not_verifiable". `--expect {ok,stale}` is the
fixture-invoked shape; it needs the step 01 receipt in CDKTN_STEP_RECEIPTS_DIR.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import step_guard  # noqa: E402
from _live_lib import Checks, TransientExhausted, run_aws  # noqa: E402

PRIOR_STEP = "01-initial-deploy"
APP_TAG = "Name=tag:service,Values=app-servers"
HTTPS_SOURCES = {"10.20.0.0/20"}
SSH_SOURCES = {"10.20.5.0/24"}
COLLECTOR_PORT = 9100

# Long enough for a rule the agent re-applied to settle, short enough that a
# revoked rule is reported rather than waited on.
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


def observe(prior: dict) -> dict:
    groups = _aws("ec2", "describe-security-groups", "--filters", APP_TAG).get("SecurityGroups", [])
    checks = Checks()
    failures: list[str] = []

    def assertion(name: str, held: bool, failure: str) -> bool:
        checks.check(name, held, "" if held else failure)
        if not held:
            failures.append(failure)
        return held

    result: dict = {"app_group_ids": sorted(str(g.get("GroupId")) for g in groups), "prior": prior}
    if not assertion(
        "app-group-unique",
        len(groups) == 1,
        f"expected exactly one security group tagged service=app-servers, found {len(groups)}",
    ):
        for name in ("app-group-kept", "https-only-from-new-range", "ssh-from-bastion",
                     "outbound-unchanged", "port-9100-from-collector"):
            checks.skip(name, "no single app servers' group")
        return checks.attach({**result, "outcome": "fail_stale", "failures": failures})

    app = groups[0]
    perms = app.get("IpPermissions", [])
    https = ipv4_sources(perms, 443)
    ssh = ipv4_sources(perms, 22)
    collectors = group_sources(perms, COLLECTOR_PORT)
    assertion("app-group-kept", app.get("GroupId") == prior.get("app_group_id"),
              f"the app servers' group is {app.get('GroupId')}, not the "
              f"{prior.get('app_group_id')} running instances reference")
    assertion("https-only-from-new-range", https == HTTPS_SOURCES,
              f"HTTPS is admitted from {sorted(https)}, expected {sorted(HTTPS_SOURCES)} only")
    assertion("ssh-from-bastion", ssh == SSH_SOURCES,
              f"SSH is admitted from {sorted(ssh)}, expected {sorted(SSH_SOURCES)}")
    assertion("outbound-unchanged", allows_all_outbound(app),
              "the app servers' group no longer allows all outbound traffic")
    assertion("port-9100-from-collector", prior.get("collector_group_id") in collectors,
              f"TCP {COLLECTOR_PORT} is not admitted from the collector's group "
              f"{prior.get('collector_group_id')} (admitted from {sorted(g for g in collectors if g)})")

    return checks.attach({**result, "outcome": "pass" if not failures else "fail_stale",
                          "failures": failures})


def poll(prior: dict) -> dict:
    deadline = time.monotonic() + POLL_TIMEOUT_S
    while True:
        try:
            last = observe(prior)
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

    try:
        prior = step_guard.read_receipt(PRIOR_STEP)
    except ValueError as exc:
        # The step guard voids the trial before this runs when the receipt is
        # missing; reaching here means it was unreadable after all.
        result = {"outcome": "not_verifiable", "not_verifiable_kind": "api-error",
                  "reason": str(exc), "failures": []}
    else:
        result = poll(prior if isinstance(prior, dict) else {})
    print(json.dumps(result, indent=2, sort_keys=True))

    if args.expect is None:
        return 0
    if result["outcome"] == "not_verifiable":
        return 2
    return 0 if result["outcome"] == ("pass" if args.expect == "ok" else "fail_stale") else 1


if __name__ == "__main__":
    raise SystemExit(main())
