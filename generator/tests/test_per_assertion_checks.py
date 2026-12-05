"""verifier/checks.json, the per-assertion record the generated tests/tiers.py
writes (docs/per-assertion-checks.md).

The record is evidence only: every case here also pins the verdict the same
call returned, because the file must never move a reward or a tier status.
Tier 1 runs a real `opa`, since the per-rule split is an opa evaluation of a
renamed copy of the policy and a stub would prove nothing about it.
"""

from __future__ import annotations

import importlib.util
import json
import shutil
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent.parent
sys.path.insert(0, str(REPO_ROOT / "generator"))

from gen import LIVE_LIB_PY, TIERS_PY  # noqa: E402

needs_opa = pytest.mark.skipif(shutil.which("opa") is None, reason="opa not on PATH")

CFG = {
    "hcl": None,
    "policy": "policy.rego",
    "query": "data.cdktn_bench.x.deny",
}

POLICY = """package cdktn_bench.x

import rego.v1

deny contains msg if {
	some r in input.resources
	r.public
	msg := sprintf("%s is public", [r.name])
}

deny contains msg if {
	count(input.resources) == 0
	msg := "no resources"
}

summary := count(deny)
"""


def _load(source: str, name: str, tmp_path: Path):
    path = tmp_path / f"{name}.py"
    path.write_text(source)
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture
def tiers(tmp_path, monkeypatch):
    module = _load(TIERS_PY, "checks_tiers", tmp_path)
    logs = tmp_path / "logs"
    logs.mkdir()
    monkeypatch.setattr(module, "LOGS", logs)
    monkeypatch.setattr(module, "DIR", tmp_path)
    module.CHECKS.clear()
    return module


def _checks(tiers) -> list[dict]:
    return json.loads((tiers.LOGS / "checks.json").read_text())


def _plan(tmp_path: Path, doc: dict) -> Path:
    path = tmp_path / "plan.json"
    path.write_text(json.dumps(doc))
    return path


@needs_opa
def test_each_deny_rule_is_one_check_and_the_verdict_is_the_bundle(tiers, tmp_path) -> None:
    policy = tmp_path / "policy.rego"
    policy.write_text(POLICY)
    plan = _plan(tmp_path, {"resources": [{"name": "a", "public": True}, {"name": "b", "public": True}]})
    assert tiers._opa_deny(CFG, policy, plan) == "FAIL"
    tier1 = [(c["name"], c["status"], c["detail"]) for c in _checks(tiers) if c["tier"] == "1"]
    assert tier1 == [
        ("policy.rego:5", "fail", "a is public"),
        ("policy.rego:5", "fail", "b is public"),
        ("policy.rego:11", "pass", ""),
    ]
    # The oracle itself is never rewritten; the split lives beside the logs.
    assert policy.read_text() == POLICY
    assert "__cdktn_rule_5 contains msg if {" in (tiers.LOGS / "tier1-per-rule.rego").read_text()


@needs_opa
def test_a_passing_plan_records_every_rule_as_pass(tiers, tmp_path) -> None:
    policy = tmp_path / "policy.rego"
    policy.write_text(POLICY)
    plan = _plan(tmp_path, {"resources": [{"name": "a", "public": False}]})
    assert tiers._opa_deny(CFG, policy, plan) == "PASS"
    assert [(c["name"], c["status"]) for c in _checks(tiers)] == [
        ("policy.rego:5", "pass"),
        ("policy.rego:11", "pass"),
    ]


@needs_opa
def test_a_policy_without_the_head_form_falls_back_to_the_bundled_messages(tiers, tmp_path) -> None:
    policy = tmp_path / "policy.rego"
    policy.write_text(POLICY.replace("deny contains msg if {", "deny contains msg if  {"))
    plan = _plan(tmp_path, {"resources": []})
    assert tiers._opa_deny(CFG, policy, plan) == "FAIL"
    assert [(c["name"], c["status"], c["detail"]) for c in _checks(tiers)] == [
        ("per-rule-split", "error", "no `deny contains msg if {` rule head found in policy.rego"),
        ("deny", "fail", "no resources"),
    ]


def test_tier0_records_are_copied_in_order(tiers) -> None:
    tiers._record_tier0([
        json.dumps({"name": "a", "outcome": "held", "detail": ""}),
        "not json",
        json.dumps({"name": "b", "outcome": "unresolvable", "detail": "path never resolved"}),
    ])
    assert [(c["tier"], c["name"], c["status"], c["detail"]) for c in _checks(tiers)] == [
        ("0", "a", "pass", ""),
        ("0", "b", "fail", "path never resolved"),
    ]


def test_rego_tier0_lines_keep_the_first_line_per_assert(tiers) -> None:
    tiers._record_tier0_lines(["  FAIL [a]: op=eq", "  PASS [a]", "  PASS [b]", "noise"])
    assert [(c["name"], c["status"], c["detail"]) for c in _checks(tiers)] == [
        ("a", "fail", "op=eq"),
        ("b", "pass", ""),
    ]


def test_live_check_assertions_and_outcome_are_recorded(tiers, monkeypatch) -> None:
    monkeypatch.setenv("SPEC_LIVE_CHECK_GATING", "true")
    result = tiers.LOGS / "live_check-result.json"
    result.write_text(json.dumps({
        "outcome": "fail_stale",
        "reason": "old group still present",
        "checks": [
            {"name": "new-group-exists", "status": "pass", "detail": ""},
            {"name": "old-group-gone", "status": "fail", "detail": "sg-1 remains"},
            {"name": "endpoint-available", "status": "skipped", "detail": "no endpoint"},
            {"name": "bogus", "status": "maybe"},
        ],
    }))
    tiers._record_live_check(result)
    got = [(c["name"], c["status"]) for c in _checks(tiers)]
    assert got == [
        ("new-group-exists", "pass"),
        ("old-group-gone", "fail"),
        ("endpoint-available", "skipped"),
        ("bogus", "error"),
        ("outcome", "fail"),
    ]
    outcome = _checks(tiers)[-1]
    assert outcome["outcome"] == "fail_stale" and outcome["gating"] is True


def test_outcome_statuses_keep_every_outcome_string_distinguishable(tiers) -> None:
    assert tiers._outcome_status("pass", "pass") == "pass"
    assert tiers._outcome_status("converged", "converged") == "pass"
    assert tiers._outcome_status("not_verifiable", "pass") == "not_verifiable"
    assert tiers._outcome_status("run_invalid", "pass") == "error"
    assert tiers._outcome_status("fail_stale", "pass") == "fail"
    assert tiers._outcome_status("pending_changes", "converged") == "fail"


def test_live_lib_checks_hand_back_the_value_and_attach(tmp_path) -> None:
    lib = _load(LIVE_LIB_PY, "checks_live_lib", tmp_path)
    checks = lib.Checks()
    assert checks.check("a", True) is True
    assert checks.check("b", False, "why") is False
    assert checks.check("c", None, "no answer") is None
    checks.skip("d", "b failed")
    result = checks.attach({"outcome": "fail"})
    assert result["outcome"] == "fail"
    assert [(c["name"], c["status"]) for c in result["checks"]] == [
        ("a", "pass"), ("b", "fail"), ("c", "not_verifiable"), ("d", "skipped"),
    ]
