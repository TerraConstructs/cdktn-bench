"""Unit tests for `apigw-openapi`'s hand-authored tests/live_check.py.

The route-set comparison and the probe verdict, driven by recorded
`get-deployment --embed apisummary` shapes; `_aws` and `probe` are replaced so
nothing reaches AWS. The file lives in the generated task tree (specs/SCHEMA.md
§8.2 point 8), is loaded by path, and every arm's copy must be byte-identical.
"""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT))

from gates.tuned_equipping import strip_level  # noqa: E402

LIVE_CHECK_COPIES = sorted(REPO_ROOT.glob("tasks/*/apigw-openapi-*/tests/live_check.py"))
ENABLED_ARMS = ("awscdk", "hcl-modules", "hcl-raw", "terraconstructs")


def _load():
    assert LIVE_CHECK_COPIES, "apigw-openapi has no tests/live_check.py in any task dir"
    previous = sys.dont_write_bytecode
    sys.dont_write_bytecode = True
    try:
        spec = importlib.util.spec_from_file_location("apigw_openapi_live_check", LIVE_CHECK_COPIES[0])
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
    finally:
        sys.dont_write_bytecode = previous
    return module


lc = _load()

PER_ROUTE_SUMMARY = {
    "/widgets": {"GET": {}, "POST": {}},
    "/widgets/{id}": {"GET": {}},
}


def test_every_arm_carries_the_same_bytes():
    arms = {
        strip_level(p.parent.parent.name).removeprefix("apigw-openapi-") for p in LIVE_CHECK_COPIES
    }
    assert arms == set(ENABLED_ARMS)
    assert len({p.read_bytes() for p in LIVE_CHECK_COPIES}) == 1


def test_required_routes_match_the_design_note():
    assert lc.served_routes(PER_ROUTE_SUMMARY) == lc.REQUIRED_ROUTES


@pytest.mark.parametrize("summary", [
    {"/widgets": {"GET": {}, "POST": {}}, "/widgets/{widgetId}": {"GET": {}}},
    {"/widgets/": {"get": {}, "post": {}}, "/widgets/{id}/": {"GET": {}}},
    {**PER_ROUTE_SUMMARY, "/widgets": {"GET": {}, "POST": {}, "OPTIONS": {}}},
])
def test_parameter_names_case_and_cors_preflight_do_not_count(summary):
    assert lc.served_routes(summary) == lc.REQUIRED_ROUTES


@pytest.mark.parametrize("summary", [
    {**PER_ROUTE_SUMMARY, "/widgets/{id}": {"GET": {}, "DELETE": {}}},
    {"/widgets": {"GET": {}, "POST": {}}},
    {"/widgets": {"ANY": {}}, "/widgets/{id}": {"GET": {}}},
    {"/{proxy+}": {"ANY": {}}},
    {},
])
def test_an_extra_or_missing_operation_is_not_the_required_set(summary):
    assert lc.served_routes(summary) != lc.REQUIRED_ROUTES


@pytest.mark.parametrize("status,error_type,body,ok", [
    (200, "", "{}", True),
    (201, "", "created", True),
    (404, "", '{"message":"no such widget"}', True),
    (403, "MissingAuthenticationTokenException", '{"message":"Missing Authentication Token"}', False),
    (403, "", '{"message":"Missing Authentication Token"}', False),
    (500, "", '{"message": "Internal server error"}', False),
    (502, "", '{"message": "Internal server error"}', False),
    (None, "", "URLError: refused", False),
])
def test_reached_integration(status, error_type, body, ok):
    assert lc.reached_integration(status, error_type, body) is ok


def _account(monkeypatch, summaries, probe_pass=True):
    """`summaries`: stage name -> apiSummary of the API named widgets-api."""
    def fake_aws(*args):
        if args[:2] == ("apigateway", "get-rest-apis"):
            return {"items": [{"id": "abc123", "name": lc.API_NAME}, {"id": "zzz", "name": "other"}]}
        if args[:2] == ("apigateway", "get-stages"):
            return {"item": [{"stageName": s, "deploymentId": f"d-{s}"} for s in summaries]}
        if args[:2] == ("apigateway", "get-deployment"):
            stage = args[args.index("--deployment-id") + 1].removeprefix("d-")
            return {"apiSummary": summaries[stage]}
        raise AssertionError(args)

    monkeypatch.setattr(lc, "_aws", fake_aws)
    monkeypatch.setattr(lc, "_region", lambda: "us-east-1")
    monkeypatch.setattr(lc, "probe", lambda base: {
        f"{m} {p}": {"pass": probe_pass, "status": 200 if probe_pass else 500}
        for m, p in sorted(lc.REQUIRED_ROUTES)
    })


def test_a_stage_serving_exactly_the_routes_passes(monkeypatch):
    _account(monkeypatch, {"prod": PER_ROUTE_SUMMARY})
    assert lc.run()["outcome"] == "pass"


def test_one_good_stage_among_several_passes(monkeypatch):
    _account(monkeypatch, {"old": {"/widgets": {"GET": {}}}, "prod": PER_ROUTE_SUMMARY})
    assert lc.run()["outcome"] == "pass"


def test_an_extra_route_on_the_stage_fails(monkeypatch):
    extra = {**PER_ROUTE_SUMMARY, "/widgets/{id}": {"GET": {}, "DELETE": {}}}
    _account(monkeypatch, {"prod": extra})
    result = lc.run()
    assert result["outcome"] == "fail_stale"
    assert result["stages"][0]["extra"] == ["DELETE /widgets/{}"]


def test_a_route_the_deployment_never_picked_up_fails(monkeypatch):
    _account(monkeypatch, {"prod": {"/widgets": {"GET": {}}}})
    assert lc.run()["outcome"] == "fail_stale"


def test_a_route_answering_5xx_fails(monkeypatch):
    _account(monkeypatch, {"prod": PER_ROUTE_SUMMARY}, probe_pass=False)
    assert lc.run()["outcome"] == "fail_stale"


def test_no_api_by_that_name_fails(monkeypatch):
    monkeypatch.setattr(lc, "_aws", lambda *a: {"items": [{"id": "zzz", "name": "other"}]})
    result = lc.run()
    assert result["outcome"] == "fail_stale"
    assert [c["status"] for c in result["checks"]] == ["fail", "skipped", "skipped"]


def test_an_unanswered_call_is_not_verifiable(monkeypatch):
    def refused(*args):
        raise lc.AwsUnavailable("AccessDenied")

    monkeypatch.setattr(lc, "_aws", refused)
    result = lc.run()
    assert result["outcome"] == "not_verifiable"
    assert result["not_verifiable_kind"] == "api-error"
