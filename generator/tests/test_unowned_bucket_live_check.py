"""s3-notification-on-unowned-bucket's two hand-authored live checks, offline.

Each check uploads one probe per prefix and waits for the function's logs or
the media queue to show it. A fake `aws` stands in for the account: it records
the probe keys and answers the log and queue reads from the prefixes the case
says are wired. Pinned per branch: the outcome, and the status of every named
assertion. Nothing here reaches a network.
"""

from __future__ import annotations

import importlib.util
import json
import shutil
from pathlib import Path

import gen
import pytest
from spec_model import load_spec

REPO_ROOT = Path(__file__).resolve().parents[2]
SPEC = load_spec(REPO_ROOT / "specs" / "s3-notification-on-unowned-bucket.yaml")
ACCOUNT = "123456789012"
STEPS = {
    "01-initial-deploy": (("incoming/",), ("uploads/",)),
    "02-change-request": (("incoming/", "incoming-hd/"), ("uploads/", "exports/")),
}


def _paths(step: str) -> list[Path]:
    return [gen.task_dir(SPEC, arm) / "steps" / step / "tests" / "live_check.py"
            for arm in SPEC.arms.enabled_arms()]


def _load(step: str, tmp: Path):
    """Imported from a copy, so no __pycache__ lands in a generated tests/."""
    source = _paths(step)[0]
    tmp.mkdir(parents=True, exist_ok=True)
    shutil.copy(source, tmp / "live_check.py")
    shutil.copy(source.parent / "_live_lib.py", tmp / "_live_lib.py")
    spec = importlib.util.spec_from_file_location(f"unowned_{step[:2]}", tmp / "live_check.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class FakeAccount:
    """`wired` holds the prefixes whose probes arrive: function prefixes in the
    log group, media prefixes on the queue."""

    def __init__(self, wired: set[str], *, bucket: bool = True, refuse: str | None = None,
                 transient: str | None = None, exhausted=None) -> None:
        self.wired, self.bucket, self.refuse = wired, bucket, refuse
        self.transient, self.exhausted = transient, exhausted
        self.keys: list[str] = []
        self.deleted: list[str] = []

    def __call__(self, args, **_kw):
        op = " ".join(args[:2])
        if self.transient and op == self.transient:
            raise self.exhausted(op, 4, 90.0, "Throttling")
        if self.refuse and op == self.refuse:
            return 254, "", "An error occurred (AccessDenied)"
        if op == "sts get-caller-identity":
            return 0, json.dumps({"Account": ACCOUNT}), ""
        if op == "s3api get-bucket-notification-configuration":
            if not self.bucket:
                return 254, "", "An error occurred (NoSuchBucket)"
            return 0, json.dumps({"QueueConfigurations": [{
                "Id": "media-ingest", "Events": ["s3:ObjectCreated:*"],
                "Filter": {"Key": {"FilterRules": [{"Name": "Prefix", "Value": "uploads/"}]}},
            }]}), ""
        if op == "sqs get-queue-url":
            return 0, json.dumps({"QueueUrl": f"https://sqs/{ACCOUNT}/q"}), ""
        if op == "s3api put-object":
            self.keys.append(args[args.index("--key") + 1])
            return 0, "{}", ""
        if op == "lambda list-functions":
            return 0, json.dumps({"Functions": [{"FunctionName": "thumbnail-generator"}]}), ""
        if op == "logs filter-log-events":
            events = [{"message": f"{k}\n"} for k in self._arrived()]
            return 0, json.dumps({"events": events}), ""
        if op == "sqs receive-message":
            msgs = [{"Body": json.dumps({"Records": [{"s3": {"object": {"key": k}}}]}),
                     "ReceiptHandle": f"rh-{k}"} for k in self._arrived() if k not in self.deleted]
            return 0, json.dumps({"Messages": msgs} if msgs else {}), ""
        if op == "sqs delete-message":
            self.deleted.append(args[args.index("--receipt-handle") + 1][3:])
            return 0, "", ""
        raise AssertionError(f"unexpected aws call: {args}")

    def _arrived(self) -> list[str]:
        return [k for k in self.keys if any(k.startswith(p) for p in self.wired)]


def _run(step: str, tmp: Path, monkeypatch: pytest.MonkeyPatch, **account) -> tuple[dict, FakeAccount]:
    module = _load(step, tmp)
    fake = FakeAccount(exhausted=module.TransientExhausted, **account)
    monkeypatch.setattr(module, "run_aws", fake)
    monkeypatch.setattr(module, "POLL_TIMEOUT_S", 0.05)
    monkeypatch.setattr(module, "POLL_INTERVAL_S", 0)
    monkeypatch.setattr(module.time, "sleep", lambda _s: None)
    return module.run(), fake


def _statuses(result: dict) -> dict[str, str]:
    return {c["name"]: c["status"] for c in result["checks"]}


def _every_prefix(step: str) -> set[str]:
    fn, media = STEPS[step]
    return {*fn, *media}


@pytest.mark.parametrize("step", STEPS)
def test_every_enabled_arm_ships_the_same_bytes(step: str) -> None:
    paths = _paths(step)
    assert len(paths) == 4
    assert len({p.read_bytes() for p in paths}) == 1


@pytest.mark.parametrize("step", STEPS)
def test_everything_wired_passes(step, tmp_path, monkeypatch) -> None:
    result, fake = _run(step, tmp_path, monkeypatch, wired=_every_prefix(step))
    assert result["outcome"] == "pass"
    assert set(_statuses(result).values()) == {"pass"}
    fn, media = STEPS[step]
    assert sorted(k.split("probe")[0] for k in fake.keys) == sorted([*fn, *media])
    assert len(fake.deleted) == len(media), "only the media probes are taken off the queue"


@pytest.mark.parametrize("step", STEPS)
@pytest.mark.parametrize("dropped", ["incoming/", "uploads/"])
def test_a_probe_that_never_arrives_fails(step, dropped, tmp_path, monkeypatch) -> None:
    result, _ = _run(step, tmp_path, monkeypatch, wired=_every_prefix(step) - {dropped})
    assert result["outcome"] == "fail"
    failed = {n for n, s in _statuses(result).items() if s == "fail"}
    suffix = "runs-function" if dropped == "incoming/" else "reaches-media-queue"
    assert failed == {f"{dropped.rstrip('/')}-{suffix}"}


@pytest.mark.parametrize("dropped", ["incoming-hd/", "exports/"])
def test_step_two_grades_its_own_prefixes(dropped, tmp_path, monkeypatch) -> None:
    step = "02-change-request"
    result, _ = _run(step, tmp_path, monkeypatch, wired=_every_prefix(step) - {dropped})
    assert result["outcome"] == "fail"
    failed = {n for n, s in _statuses(result).items() if s == "fail"}
    assert failed == {"incoming-hd-runs-function" if dropped == "incoming-hd/" else "exports-reaches-media-queue"}


def test_step_one_names_nothing_from_step_two() -> None:
    text = _paths("01-initial-deploy")[0].read_text()
    for word in SPEC.agent_deny_vocab:
        assert word not in text


@pytest.mark.parametrize("step", STEPS)
def test_a_missing_media_bucket_fails(step, tmp_path, monkeypatch) -> None:
    result, fake = _run(step, tmp_path, monkeypatch, wired=_every_prefix(step), bucket=False)
    assert result["outcome"] == "fail"
    assert fake.keys == []


@pytest.mark.parametrize("step", STEPS)
def test_a_refused_read_voids(step, tmp_path, monkeypatch) -> None:
    result, _ = _run(step, tmp_path, monkeypatch, wired=_every_prefix(step), refuse="lambda list-functions")
    assert (result["outcome"], result["not_verifiable_kind"]) == ("not_verifiable", "api-error")


@pytest.mark.parametrize("step", STEPS)
def test_an_unanswered_read_voids(step, tmp_path, monkeypatch) -> None:
    result, _ = _run(step, tmp_path, monkeypatch, wired=_every_prefix(step), transient="sts get-caller-identity")
    assert (result["outcome"], result["not_verifiable_kind"]) == ("not_verifiable", "transient-exhausted")
