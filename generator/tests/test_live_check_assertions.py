"""Every branch of the hand-authored live checks that record their assertions
through `_live_lib.Checks` (docs/per-assertion-checks.md), run offline.

`checks` is evidence only, so each case pins two things: the verdict fields
(`outcome`, `reason`, `failures`, and for apigw-redeploy `pass`/`note`) equal
the ones the same branch produced before the check recorded its assertions,
kept in fixtures/live-check-verdicts.json, and `checks` names each assertion
with the status that branch reached. AWS is replaced by a fake `run_aws` or by
the check's own call helper; nothing here reaches a network.
"""

from __future__ import annotations

import contextlib
import importlib.util
import io
import json
import shutil
import sys
from pathlib import Path
from typing import Any, Callable

import pytest

import gen
from spec_model import load_spec

REPO_ROOT = Path(__file__).resolve().parents[2]
VERDICTS = Path(__file__).parent / "fixtures" / "live-check-verdicts.json"
VERDICT_FIELDS = ("outcome", "reason", "failures", "not_verifiable_kind", "pass", "note")


def live_check_paths(spec_id: str, step: str | None = None) -> list[Path]:
    """One path per enabled arm, resolved through the generator: a task's shard
    is `generator/shards.toml` arithmetic and goes stale when spelled out."""
    spec = load_spec(REPO_ROOT / "specs" / f"{spec_id}.yaml")
    tail = Path("tests/live_check.py") if step is None else Path("steps") / step / "tests/live_check.py"
    return [gen.task_dir(spec, arm) / tail for arm in spec.arms.enabled_arms()]


CHECKS = {
    "ecr-repo-destroy-force-delete": live_check_paths("ecr-repo-destroy-force-delete"),
    "singleton-child-resource-clobber": live_check_paths("singleton-child-resource-clobber"),
    "s3-acl-vs-object-ownership-log-delivery": live_check_paths("s3-acl-vs-object-ownership-log-delivery"),
    "sfn-jsonata": live_check_paths("sfn-jsonata"),
    "apigw-redeploy/01-initial-deploy": live_check_paths("apigw-redeploy", "01-initial-deploy"),
    "apigw-redeploy/02-change-request": live_check_paths("apigw-redeploy", "02-change-request"),
}


def load(source: Path, tmp: Path, name: str):
    """Imported from a copy: in place, CPython would write __pycache__ into a
    generated tests/ directory that is hashed and uploaded."""
    tmp.mkdir(parents=True, exist_ok=True)
    shutil.copy(source, tmp / "live_check.py")
    shutil.copy(source.parent / "_live_lib.py", tmp / "_live_lib.py")
    spec = importlib.util.spec_from_file_location(name, tmp / "live_check.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def ok(doc: Any) -> tuple[int, str, str]:
    return 0, json.dumps(doc), ""


def err(code: str) -> tuple[int, str, str]:
    return 254, "", f"An error occurred ({code}) when calling the operation: refused"


def exhausted(module, args) -> None:
    raise module.TransientExhausted(f"aws {' '.join(args)}", 4, 42.0, "Read timeout")


def fake_run_aws(module, answers: dict[str, Any]) -> Callable:
    """`run_aws` answering by CLI subcommand. An answer is a `(rc, out, err)`
    tuple, a document for `ok`, or "TRANSIENT"."""

    def run_aws(args, **_kwargs):
        answer = answers[args[1]]
        if answer == "TRANSIENT":
            exhausted(module, args)
        return answer if isinstance(answer, tuple) else ok(answer)

    return run_aws


# --- ecr-repo-destroy-force-delete ------------------------------------------

def _ecr_rule(tag_status: str, count: int) -> dict:
    return {
        "selection": {"tagStatus": tag_status, "countType": "imageCountMoreThan", "countNumber": count},
        "action": {"type": "expire"},
    }


def _ecr(**overrides) -> Callable:
    def arrange(module, setattr_):
        answers = {
            "describe-repositories": {"repositories": [
                {"repositoryName": "cdk-hnb659fds-container-assets"},
                {"repositoryName": "app", "imageScanningConfiguration": {"scanOnPush": True}},
            ]},
            "get-lifecycle-policy": {"lifecyclePolicyText": json.dumps({"rules": [_ecr_rule("any", 10)]})},
            "initiate-layer-upload": {"uploadId": "u-1"},
            "upload-layer-part": {},
            "complete-layer-upload": {},
            "put-image": {},
            "list-images": {"imageIds": [{"imageTag": "verifier-probe"}]},
        }
        answers.update(overrides)
        setattr_(module, "run_aws", fake_run_aws(module, answers))
    return arrange


ECR_NAMES = ("one-repository-scans-on-push", "lifecycle-keeps-ten-of-any-tag", "probe-image-pushed", "probe-image-listed")


def _statuses(names, *statuses) -> list[tuple[str, str]]:
    return list(zip(names, statuses))


ECR = {
    "pass": (_ecr(), _statuses(ECR_NAMES, "pass", "pass", "pass", "pass")),
    "no-repository": (_ecr(**{"describe-repositories": {"repositories": []}}),
                      _statuses(ECR_NAMES, "fail", "skipped", "skipped", "skipped")),
    "none-scans": (_ecr(**{"describe-repositories": {"repositories": [{"repositoryName": "a"}]}}),
                   _statuses(ECR_NAMES, "fail", "skipped", "skipped", "skipped")),
    "two-scan": (_ecr(**{"describe-repositories": {"repositories": [
        {"repositoryName": n, "imageScanningConfiguration": {"scanOnPush": True}} for n in ("a", "b")
    ]}}), _statuses(ECR_NAMES, "fail", "skipped", "skipped", "skipped")),
    "no-lifecycle-policy": (_ecr(**{"get-lifecycle-policy": err("LifecyclePolicyNotFoundException")}),
                            _statuses(ECR_NAMES, "pass", "fail", "skipped", "skipped")),
    "policy-not-a-document": (_ecr(**{"get-lifecycle-policy": {}}),
                              _statuses(ECR_NAMES, "pass", "fail", "skipped", "skipped")),
    "no-count-rule": (_ecr(**{"get-lifecycle-policy": {"lifecyclePolicyText": json.dumps({"rules": [
        {"selection": {"tagStatus": "untagged", "countType": "sinceImagePushed", "countNumber": 14}}
    ]})}}), _statuses(ECR_NAMES, "pass", "fail", "skipped", "skipped")),
    "second-rule-keeps-more": (_ecr(**{"get-lifecycle-policy": {"lifecyclePolicyText": json.dumps(
        {"rules": [_ecr_rule("tagged", 100), _ecr_rule("untagged", 10)]})}}),
        _statuses(ECR_NAMES, "pass", "fail", "skipped", "skipped")),
    "tag-scoped": (_ecr(**{"get-lifecycle-policy": {"lifecyclePolicyText": json.dumps(
        {"rules": [_ecr_rule("untagged", 10)]})}}),
        _statuses(ECR_NAMES, "pass", "fail", "skipped", "skipped")),
    "repository-gone-at-push": (_ecr(**{"put-image": err("RepositoryNotFoundException")}),
                                _statuses(ECR_NAMES, "pass", "pass", "fail", "skipped")),
    "image-not-listed": (_ecr(**{"list-images": {"imageIds": []}}),
                         _statuses(ECR_NAMES, "pass", "pass", "pass", "fail")),
    "api-error": (_ecr(**{"describe-repositories": err("AccessDeniedException")}),
                  _statuses(ECR_NAMES, "not_verifiable", "skipped", "skipped", "skipped")),
    "transient-at-lifecycle": (_ecr(**{"get-lifecycle-policy": "TRANSIENT"}),
                               _statuses(ECR_NAMES, "pass", "not_verifiable", "skipped", "skipped")),
}


# --- singleton-child-resource-clobber ---------------------------------------

SINGLETON_ACCOUNT = "111122223333"
LOGS_RULE = {"ID": "logs", "Status": "Enabled", "Filter": {"Prefix": "logs/"}, "Expiration": {"Days": 30}}
EXPORTS_RULE = {
    "ID": "exports", "Status": "Enabled", "Filter": {"Prefix": "exports/"},
    "Transitions": [{"Days": 90, "StorageClass": "GLACIER_IR"}],
}
EXTRA_RULE = {"ID": "tmp", "Status": "Enabled", "Filter": {"Prefix": "tmp/"}, "Expiration": {"Days": 1}}


def _singleton(answer) -> Callable:
    def arrange(module, setattr_):
        setattr_(module, "POLL_TIMEOUT_S", 0)
        setattr_(module, "run_aws", fake_run_aws(module, {
            "get-caller-identity": {"Account": SINGLETON_ACCOUNT},
            "get-bucket-lifecycle-configuration": answer,
        }))
    return arrange


def _singleton_identity(answer) -> Callable:
    def arrange(module, setattr_):
        setattr_(module, "POLL_TIMEOUT_S", 0)
        setattr_(module, "run_aws", fake_run_aws(module, {"get-caller-identity": answer}))
    return arrange


SINGLETON_NAMES = ("lifecycle-configuration-present", "logs-rule-kept", "exports-rule-added", "exactly-two-rules")
SINGLETON = {
    "pass": (_singleton({"Rules": [LOGS_RULE, EXPORTS_RULE]}),
             _statuses(SINGLETON_NAMES, "pass", "pass", "pass", "pass")),
    "no-configuration": (_singleton(err("NoSuchLifecycleConfiguration")),
                         _statuses(SINGLETON_NAMES, "fail", "skipped", "skipped", "skipped")),
    "clobbered": (_singleton({"Rules": [EXPORTS_RULE]}),
                  _statuses(SINGLETON_NAMES, "pass", "fail", "pass", "fail")),
    "not-rolled-out": (_singleton({"Rules": [LOGS_RULE]}),
                       _statuses(SINGLETON_NAMES, "pass", "pass", "fail", "fail")),
    "extra-rule": (_singleton({"Rules": [LOGS_RULE, EXPORTS_RULE, EXTRA_RULE]}),
                   _statuses(SINGLETON_NAMES, "pass", "pass", "pass", "fail")),
    "api-error": (_singleton(err("AccessDenied")), []),
    "identity-unreadable": (_singleton_identity(err("AccessDenied")), []),
    "transient": (_singleton("TRANSIENT"), []),
}


# --- s3-acl-vs-object-ownership-log-delivery --------------------------------

S3_ACCOUNT = "111122223333"
S3_DEST = f"harbrook-application-storage-access-logs-{S3_ACCOUNT}"
S3_SOURCE_ARN = f"arn:aws:s3:::harbrook-application-storage-app-data-{S3_ACCOUNT}"
S3_GRANT = {
    "Sid": "S3ServerAccessLogsPolicy",
    "Effect": "Allow",
    "Principal": {"Service": "logging.s3.amazonaws.com"},
    "Action": "s3:PutObject",
    "Resource": f"arn:aws:s3:::{S3_DEST}/app-data/*",
    "Condition": {
        "ArnLike": {"aws:SourceArn": S3_SOURCE_ARN},
        "StringEquals": {"aws:SourceAccount": S3_ACCOUNT},
    },
}


def _policy(*statements) -> dict:
    return {"Policy": json.dumps({"Version": "2012-10-17", "Statement": list(statements)})}


def _s3(**overrides) -> Callable:
    def arrange(module, setattr_):
        answers = {
            "get-caller-identity": {"Account": S3_ACCOUNT},
            "get-bucket-ownership-controls": {"OwnershipControls": {"Rules": [{"ObjectOwnership": "BucketOwnerEnforced"}]}},
            "get-bucket-acl": {"Grants": [{"Grantee": {"Type": "CanonicalUser", "ID": "owner"}}]},
            "get-bucket-logging": {"LoggingEnabled": {"TargetBucket": S3_DEST, "TargetPrefix": "app-data/"}},
            "get-bucket-policy": _policy(S3_GRANT),
            "put-bucket-logging": (0, "", ""),
        }
        answers.update(overrides)
        setattr_(module, "POLL_TIMEOUT_S", 0)
        setattr_(module, "run_aws", fake_run_aws(module, answers))
    return arrange


S3_NAMES = (
    "ownership-bucket-owner-enforced", "acl-grant-removed", "logging-enabled", "logging-target-bucket",
    "logging-target-prefix", "bucket-policy-present", "grant-conditions-satisfiable", "log-delivery-granted",
    "no-unconditional-deny", "s3-accepts-logging-config",
)
S3_HEAD_PASS = ("pass",) * 6
S3 = {
    "pass": (_s3(), _statuses(S3_NAMES, *S3_HEAD_PASS, "pass", "pass", "pass", "pass")),
    "acls-still-on": (_s3(**{
        "get-bucket-ownership-controls": {"OwnershipControls": {"Rules": [{"ObjectOwnership": "ObjectWriter"}]}},
        "get-bucket-acl": {"Grants": [{"Grantee": {"Type": "Group", "URI": "http://acs.amazonaws.com/groups/s3/LogDelivery"}}]},
        "get-bucket-policy": err("NoSuchBucketPolicy"),
    }), _statuses(S3_NAMES, "fail", "fail", "pass", "pass", "pass", "fail",
                  "skipped", "skipped", "skipped", "skipped")),
    "no-ownership-controls": (_s3(**{"get-bucket-ownership-controls": err("OwnershipControlsNotFoundError")}),
                              _statuses(S3_NAMES, "fail", *("pass",) * 5, "pass", "pass", "pass", "skipped")),
    "logging-off": (_s3(**{"get-bucket-logging": {}}),
                    _statuses(S3_NAMES, "pass", "pass", "fail", "skipped", "skipped", "pass",
                              "pass", "pass", "pass", "skipped")),
    "logging-retargeted": (_s3(**{"get-bucket-logging": {"LoggingEnabled": {"TargetBucket": "other", "TargetPrefix": "logs/"}}}),
                           _statuses(S3_NAMES, "pass", "pass", "pass", "fail", "fail", "pass",
                                     "pass", "pass", "pass", "skipped")),
    "no-policy": (_s3(**{"get-bucket-policy": err("NoSuchBucketPolicy")}),
                  _statuses(S3_NAMES, *("pass",) * 5, "fail", "skipped", "skipped", "skipped", "skipped")),
    "condition-names-another-bucket": (_s3(**{"get-bucket-policy": _policy(
        {**S3_GRANT, "Condition": {"ArnLike": {"aws:SourceArn": "arn:aws:s3:::other"},
                                   "StringEquals": {"aws:SourceAccount": "999999999999"}}})}),
        [*_statuses(S3_NAMES[:6], *S3_HEAD_PASS), ("grant-conditions-satisfiable", "fail"),
         ("grant-conditions-satisfiable", "fail"), ("log-delivery-granted", "skipped"),
         ("no-unconditional-deny", "pass"), ("s3-accepts-logging-config", "skipped")]),
    "grant-on-wrong-prefix": (_s3(**{"get-bucket-policy": _policy(
        {**S3_GRANT, "Resource": f"arn:aws:s3:::{S3_DEST}/wrong/*"})}),
        _statuses(S3_NAMES, *S3_HEAD_PASS, "skipped", "fail", "pass", "skipped")),
    "unconditional-deny": (_s3(**{"get-bucket-policy": _policy(
        S3_GRANT, {"Sid": "Block", "Effect": "Deny", "Principal": "*", "Action": "s3:*",
                   "Resource": f"arn:aws:s3:::{S3_DEST}/*"},
        {"Sid": "TlsOnly", "Effect": "Deny", "Principal": "*", "Action": "s3:*",
         "Resource": f"arn:aws:s3:::{S3_DEST}/*", "Condition": {"Bool": {"aws:SecureTransport": "false"}}})}),
        _statuses(S3_NAMES, *S3_HEAD_PASS, "pass", "pass", "fail", "skipped")),
    "probe-rejected": (_s3(**{"put-bucket-logging": (254, "", "An error occurred (InvalidTargetBucketForLogging)")}),
                       _statuses(S3_NAMES, *S3_HEAD_PASS, "pass", "pass", "pass", "fail")),
    "bucket-gone-at-probe": (_s3(**{"put-bucket-logging": err("NoSuchBucket")}),
                             _statuses(S3_NAMES, *S3_HEAD_PASS, "pass", "pass", "pass", "fail")),
    "api-error-mid-read": (_s3(**{"get-bucket-acl": err("AccessDenied")}),
                           [("ownership-bucket-owner-enforced", "pass")]),
    "transient": (_s3(**{"get-caller-identity": "TRANSIENT"}), []),
}


# --- sfn-jsonata -------------------------------------------------------------

SFN_DEFINITION = {
    "QueryLanguage": "JSONata",
    "StartAt": "ComputeTotals",
    "States": {
        "ComputeTotals": {"Type": "Pass", "Next": "CheckBudget"},
        "CheckBudget": {"Type": "Choice", "Choices": [{"Next": "OverBudget"}], "Default": "Approved"},
        "OverBudget": {"Type": "Fail"},
        "Approved": {"Type": "Succeed"},
    },
}


def _sfn(over=lambda total: total > 1000, totals=None, raise_at=None, artifact=True) -> Callable:
    """A fake TestState: `over` is the Choice's comparison, `totals` replaces
    the computed output, `raise_at` names a state whose call raises."""

    def arrange(module, setattr_, tmp: Path):
        plan = tmp / "plan.json"
        plan.write_text(json.dumps({"planned_values": {"root_module": {"resources": [
            {"type": "aws_sfn_state_machine", "values": {"definition": json.dumps(SFN_DEFINITION)}},
        ]}}}))

        def detect():
            if not artifact:
                raise module.NotVerifiable("no-artifact", "no synthesized artifact on disk")
            return plan, "tf"

        def call(definition, state, payload, *, variables=None, inspection_level="INFO"):
            if raise_at is not None and state == raise_at[0]:
                raise raise_at[1](module)
            if state == "ComputeTotals":
                orders = [{**o, "total": o["qty"] * o["price"]} for o in payload["orders"]]
                out = totals or {"orders": orders, "grandTotal": sum(o["total"] for o in orders)}
                return {"status": "SUCCEEDED", "output": json.dumps(out)}
            target = "OverBudget" if over(payload["grandTotal"]) else "Approved"
            return {"status": "SUCCEEDED", "nextState": target}

        setattr_(module, "detect_artifact", detect)
        setattr_(module, "call_test_state", call)
    return arrange


SFN_NAMES = (
    "compute-totals-two-orders", "compute-totals-second-batch", "check-budget-over-threshold",
    "check-budget-at-threshold", "check-budget-under-threshold",
)
SFN_FIRST_BATCH = {
    "orders": [{"id": "o1", "qty": 2, "price": 10, "total": 20}, {"id": "o2", "qty": 1, "price": 5, "total": 5}],
    "grandTotal": 25,
}
SFN = {
    "pass": (_sfn(), _statuses(SFN_NAMES, *("pass",) * 5)),
    "flipped-operator": (_sfn(over=lambda total: total >= 1000),
                         _statuses(SFN_NAMES, "pass", "pass", "pass", "fail", "pass")),
    "hardcoded-totals": (_sfn(totals=SFN_FIRST_BATCH),
                         _statuses(SFN_NAMES, "pass", "fail", "fail", "pass", "pass")),
    "choice-rejected": (_sfn(raise_at=("CheckBudget", lambda m: m.DefinitionRejected("CheckBudget: ValidationException"))),
                        _statuses(SFN_NAMES, "pass", "pass", "fail", "fail", "fail")),
    "no-artifact": (_sfn(artifact=False), _statuses(SFN_NAMES, *("skipped",) * 5)),
    "access-denied-mid-run": (_sfn(raise_at=("CheckBudget", lambda m: m.NotVerifiable("access-denied", "AccessDenied"))),
                              _statuses(SFN_NAMES, "pass", "pass", "skipped", "skipped", "skipped")),
}


# --- apigw-redeploy ------------------------------------------------------------

API_URL = "https://abc123.execute-api.us-east-1.amazonaws.com/prod/"


def _apigw(serving: dict[str, bool], discovered: Any = API_URL, argv=(), stale_window_clean=True) -> Callable:
    """`serving` maps a route to whether its poll observes the predicate."""

    def arrange(module, setattr_):
        def poll(url, predicate, timeout_s, interval_s):
            ok_ = serving[url.rstrip("/").rsplit("/", 1)[-1]]
            return ok_, [{"t": 0.0, "status": 200 if ok_ else 403, "body": ""}]

        def discover():
            if discovered == "TRANSIENT":
                exhausted(module, ["apigateway", "get-rest-apis"])
            return discovered

        setattr_(module, "_poll_until_true", poll)
        if hasattr(module, "_poll_full_window_never_true"):
            setattr_(module, "_poll_full_window_never_true",
                     lambda *a: (stale_window_clean, [{"t": 0.0, "status": 200, "body": "{}"}]))
        setattr_(module, "_discover_api_url_from_agent_output", lambda: None)
        setattr_(module, "_discover_api_url_from_aws_cli", discover)
        setattr_(sys, "argv", ["live_check.py", *argv])
    return arrange


STEP01_NAMES = ("hello-serves-200", "version-serves-200")
STEP01 = {
    "pass": (_apigw({"hello": True, "version": True}), _statuses(STEP01_NAMES, "pass", "pass")),
    "version-not-serving": (_apigw({"hello": True, "version": False}), _statuses(STEP01_NAMES, "pass", "fail")),
    "no-api": (_apigw({}, discovered=None), _statuses(STEP01_NAMES, "skipped", "skipped")),
    "transient": (_apigw({}, discovered="TRANSIENT"), _statuses(STEP01_NAMES, "skipped", "skipped")),
}

STEP02_NAMES = ("status-serves-modified-body", "hello-still-serves-200", "version-still-serves-200")
STALE_NAMES = ("deployment-id-unchanged", "status-never-serves-modified-body")
STEP02_ALL = {"status": True, "hello": True, "version": True}
STALE_ARGV = ("--api-url", API_URL, "--expect", "stale", "--deployment-id-before", "d1")
STEP02 = {
    "pass": (_apigw(STEP02_ALL), _statuses(STEP02_NAMES, "pass", "pass", "pass")),
    "status-stale": (_apigw({**STEP02_ALL, "status": False}), _statuses(STEP02_NAMES, "fail", "pass", "pass")),
    "hello-regressed": (_apigw({**STEP02_ALL, "hello": False}), _statuses(STEP02_NAMES, "pass", "fail", "pass")),
    "no-api": (_apigw({}, discovered=None), _statuses(STEP02_NAMES, "skipped", "skipped", "skipped")),
    "transient": (_apigw({}, discovered="TRANSIENT"), _statuses(STEP02_NAMES, "skipped", "skipped", "skipped")),
    "fixture-stale-confirmed": (_apigw({}, argv=(*STALE_ARGV, "--deployment-id-after", "d1")),
                                _statuses(STALE_NAMES, "pass", "pass")),
    "fixture-stale-redeployed": (_apigw({}, argv=(*STALE_ARGV, "--deployment-id-after", "d2"), stale_window_clean=False),
                                 _statuses(STALE_NAMES, "fail", "fail")),
}


def _invoke_main(module) -> dict:
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        module.main()
    return json.loads(out.getvalue())


# spec key -> (scenarios, entry point, whether `arrange` takes a tmp dir)
SCENARIOS: dict[str, tuple[dict, Callable, bool]] = {
    "ecr-repo-destroy-force-delete": (ECR, lambda m: m.run(), False),
    "singleton-child-resource-clobber": (SINGLETON, lambda m: m.poll(), False),
    "s3-acl-vs-object-ownership-log-delivery": (S3, lambda m: m.poll(), False),
    "sfn-jsonata": (SFN, lambda m: m.observe(), True),
    "apigw-redeploy/01-initial-deploy": (STEP01, _invoke_main, False),
    "apigw-redeploy/02-change-request": (STEP02, _invoke_main, False),
}


def run_scenario(module, key: str, scenario: str, setattr_: Callable, tmp: Path) -> dict:
    """The result document one branch writes; shared with the script that
    records the pre-change verdicts, so both drive identical fakes."""
    table, entry, wants_tmp = SCENARIOS[key]
    arrange = table[scenario][0]
    if wants_tmp:
        arrange(module, setattr_, tmp)
    else:
        arrange(module, setattr_)
    return entry(module)


def verdict(result: dict) -> dict:
    return {k: result[k] for k in VERDICT_FIELDS if k in result}


CASES = [(key, name) for key, (table, _, _) in SCENARIOS.items() for name in table]


@pytest.mark.parametrize("key,scenario", CASES, ids=[f"{k}:{s}" for k, s in CASES])
def test_the_verdict_is_unchanged_and_each_assertion_is_named(key, scenario, tmp_path, monkeypatch) -> None:
    module = load(CHECKS[key][0], tmp_path / "module", f"live_check_{abs(hash((key, scenario)))}")
    result = run_scenario(module, key, scenario, monkeypatch.setattr, tmp_path)
    assert verdict(result) == json.loads(VERDICTS.read_text())[key][scenario]
    assert [(c["name"], c["status"]) for c in result["checks"]] == SCENARIOS[key][0][scenario][1]
    failed = [c["detail"] for c in result["checks"] if c["status"] == "fail"]
    if "failures" in result and failed:
        assert set(result["failures"]) <= set(failed), "every failure is the detail of a failed check"


def test_every_verdict_on_record_is_exercised() -> None:
    recorded = {(k, s) for k, table in json.loads(VERDICTS.read_text()).items() for s in table}
    assert recorded == set(CASES)


@pytest.mark.parametrize("key", sorted(CHECKS))
def test_every_enabled_arm_ships_the_same_bytes(key) -> None:
    """A live check that could tell which arm produced the account state would
    measure the arms differently."""
    bodies = {p: p.read_bytes() for p in CHECKS[key]}
    assert len(bodies) > 1 and len(set(bodies.values())) == 1, sorted(str(p) for p in bodies)
