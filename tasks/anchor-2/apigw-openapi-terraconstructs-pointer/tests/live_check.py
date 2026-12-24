#!/usr/bin/env python3
"""Live, GATING oracle of `apigw-openapi` (SCHEMA.md §5).

HAND-AUTHORED: `make gen` never overwrites it, and its bytes are identical on
every arm (oracles/tests/test_apigw_openapi_live_check.py pins that). It reads
the account, never the workspace, so it accepts every authoring shape alike:
one resource and method per route, or an OpenAPI body imported into the API.

Asserted of the REST API named `widgets-api`: some stage's deployment serves
exactly the three operations docs/widgets-api.md lists (path parameter names
and CORS `OPTIONS` methods aside), and each of them, requested on that stage,
reaches its integration -- neither API Gateway's own missing-route answer nor
a 5xx, which is what a missing invoke permission or a broken integration gives.

Fail-closed. Stdout carries a JSON `outcome`: "pass", "fail_stale" (the account
answered and contradicts the ticket) or "not_verifiable" (`not_verifiable_kind`
says why). Anything but "pass" scores 0.0 and an unanswered check voids the
row. `--expect {ok,stale}` adds a fixture's non-zero exit.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import time
import urllib.error
import urllib.request
from typing import Any

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from _live_lib import Checks, TransientExhausted, run_aws  # noqa: E402

API_NAME = "widgets-api"
REQUIRED_ROUTES = frozenset({("GET", "/widgets"), ("POST", "/widgets"), ("GET", "/widgets/{}")})
# One request per required route; `{}` takes this id.
PROBE_ID = "w-1"
# A stage deployed minutes before the verifier can still be propagating: a
# fresh stage answered 403 for up to 60s in the apigw-redeploy measurements.
PROBE_TIMEOUT_S = 120
PROBE_INTERVAL_S = 5

ASSERTIONS = ("api-found", "stage-serves-required-routes", "routes-reach-integrations")


class AwsUnavailable(RuntimeError):
    """The `aws` CLI could not be run, or refused the call -- NOT a verdict."""


def normalise_path(path: str) -> str:
    """`/widgets/{widgetId}` and `/widgets/{id}/` are the same route."""
    path = re.sub(r"\{[^}/]+\}", "{}", path)
    return path.rstrip("/") or "/"


def served_routes(api_summary: dict) -> set[tuple[str, str]]:
    """(METHOD, path) pairs a deployment's `apiSummary` serves. CORS preflight
    `OPTIONS` is not an operation the ticket asks about, so it never counts."""
    routes = set()
    for path, methods in (api_summary or {}).items():
        for method in methods or {}:
            if method.upper() != "OPTIONS":
                routes.add((method.upper(), normalise_path(path)))
    return routes


def reached_integration(status: int | None, error_type: str, body: str) -> bool:
    """True when the request got past API Gateway's routing and its integration
    answered without a server error. A 4xx from the handler itself (a 404 for an
    unknown widget) is a working route."""
    if status is None or status >= 500:
        return False
    if "MissingAuthenticationToken" in error_type or "Missing Authentication Token" in body:
        return False
    return True


def _aws(*args: str) -> Any:
    rc, out, err = run_aws(list(args))
    if rc != 0:
        raise AwsUnavailable(f"aws {' '.join(args)} exited {rc}: {err.strip()[:500]}")
    try:
        return json.loads(out or "{}")
    except ValueError as exc:
        raise AwsUnavailable(f"aws {' '.join(args)} printed non-JSON: {exc}") from exc


def _region() -> str:
    region = os.environ.get("AWS_REGION") or os.environ.get("AWS_DEFAULT_REGION")
    if region:
        return region
    _, out, _ = run_aws(["configure", "get", "region"], output_json=False)
    return out.strip() or "us-east-1"


def _request(method: str, url: str) -> tuple[int | None, str, str]:
    data = b"{}" if method == "POST" else None
    req = urllib.request.Request(url, data=data, method=method, headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:  # noqa: S310
            return resp.status, resp.headers.get("x-amzn-ErrorType", ""), resp.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as exc:
        return exc.code, exc.headers.get("x-amzn-ErrorType", ""), exc.read().decode("utf-8", "replace")
    except Exception as exc:  # noqa: BLE001 -- a refused connection is an answer to poll past
        return None, "", f"{type(exc).__name__}: {exc}"


def probe(base_url: str) -> dict[str, dict]:
    """Each required route, polled until it reaches its integration or the window closes."""
    results = {}
    for method, path in sorted(REQUIRED_ROUTES):
        url = base_url.rstrip("/") + path.replace("{}", PROBE_ID)
        deadline = time.monotonic() + PROBE_TIMEOUT_S
        while True:
            status, error_type, body = _request(method, url)
            ok = reached_integration(status, error_type, body)
            if ok or time.monotonic() >= deadline:
                break
            time.sleep(PROBE_INTERVAL_S)
        results[f"{method} {path}"] = {"pass": ok, "status": status, "error_type": error_type, "body": body[:300]}
    return results


def observe(checks: Checks) -> dict:
    apis = [a for a in _aws("apigateway", "get-rest-apis").get("items", []) if a.get("name") == API_NAME]
    if not checks.check("api-found", bool(apis), f"{len(apis)} REST API(s) named {API_NAME!r}"):
        for name in ASSERTIONS[1:]:
            checks.skip(name, "no API to read")
        return {"outcome": "fail_stale", "failures": [f"no REST API named {API_NAME!r}"]}

    stages_seen = []
    matching = []
    for api in apis:
        for stage in _aws("apigateway", "get-stages", "--rest-api-id", api["id"]).get("item", []):
            deployment = _aws(
                "apigateway", "get-deployment", "--rest-api-id", api["id"],
                "--deployment-id", stage["deploymentId"], "--embed", "apisummary",
            )
            routes = served_routes(deployment.get("apiSummary", {}))
            seen = {
                "api_id": api["id"],
                "stage": stage["stageName"],
                "routes": sorted(f"{m} {p}" for m, p in routes),
                "missing": sorted(f"{m} {p}" for m, p in REQUIRED_ROUTES - routes),
                "extra": sorted(f"{m} {p}" for m, p in routes - REQUIRED_ROUTES),
            }
            stages_seen.append(seen)
            if routes == REQUIRED_ROUTES:
                matching.append(seen)

    detail = "; ".join(
        f"{s['stage']}: missing {s['missing']}, extra {s['extra']}" for s in stages_seen
    ) or "the API has no stage"
    if not checks.check("stage-serves-required-routes", bool(matching), "" if matching else detail):
        checks.skip("routes-reach-integrations", "no stage serves the required routes")
        return {"outcome": "fail_stale", "stages": stages_seen, "failures": [detail]}

    region = _region()
    probes = {}
    for seen in matching:
        base = f"https://{seen['api_id']}.execute-api.{region}.amazonaws.com/{seen['stage']}/"
        probes[seen["stage"]] = probe(base)
        if all(r["pass"] for r in probes[seen["stage"]].values()):
            checks.check("routes-reach-integrations", True, f"stage {seen['stage']!r}")
            return {"outcome": "pass", "stages": stages_seen, "probes": probes, "failures": []}
    failing = sorted({route for p in probes.values() for route, r in p.items() if not r["pass"]})
    checks.check("routes-reach-integrations", False, f"never reached an integration: {failing}")
    return {"outcome": "fail_stale", "stages": stages_seen, "probes": probes, "failures": failing}


def run() -> dict:
    checks = Checks()
    try:
        return checks.attach(observe(checks))
    except TransientExhausted as exc:
        return checks.attach({
            "outcome": "not_verifiable", "not_verifiable_kind": exc.kind, "reason": str(exc), "failures": [],
        })
    except AwsUnavailable as exc:
        return checks.attach({
            "outcome": "not_verifiable", "not_verifiable_kind": "api-error", "reason": str(exc), "failures": [],
        })


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--expect", choices=["ok", "stale"], default=None,
                        help="fixture-invoked shape: exit non-zero unless this outcome is observed")
    args = parser.parse_args()

    result = run()
    result["scenario"] = "apigw-openapi"
    print(json.dumps(result, indent=2, sort_keys=True))
    if args.expect is None:
        return 0
    if result["outcome"] == "not_verifiable":
        print("live_check: could not read the account", file=sys.stderr)
        return 2
    expected = "pass" if args.expect == "ok" else "fail_stale"
    return 0 if result["outcome"] == expected else 1


if __name__ == "__main__":
    raise SystemExit(main())
