#!/usr/bin/env python3
"""steps/02-change-request/tests/live_check.py -- HAND-AUTHORED, byte-identical
on every arm; `make gen` never overwrites it (specs/SCHEMA.md §5, §8.2).

Asserts of the ACCOUNT, by behaviour only, after the agent's deploy:
  * an object created under `incoming/`, and one under `incoming-hd/`, in the
    media upload bucket each run a Lambda function: the key shows up in some
    function's log group;
  * an object created under `uploads/`, and one under `exports/` (the entry
    the media team added after step 01), each still reach the media queue.
Any shape that does both passes: an S3 notification, an EventBridge rule, a
copied or unmanaged media entry. The bucket and queue names end in the account
id (specs/SCHEMA.md §2.8 `name_suffix: account_id`), so nothing is read from
the agent. The probe objects stay in the bucket, and only the probe messages
are deleted from the queue.

Verdict on stdout as JSON, `outcome` one of: pass; fail (the account answered
and a probe never arrived, or a media resource is gone); not_verifiable with
`not_verifiable_kind` api-error (AWS refused a read this check needs) or
transient-exhausted (no answer), both of which void the trial.
"""

from __future__ import annotations

import json
import os
import sys
import tempfile
import time
import uuid

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from _live_lib import Checks, TransientExhausted, run_aws  # noqa: E402

BUCKET_STEM = "harbrook-media-uploads"
QUEUE_STEM = "harbrook-media-ingest"
FUNCTION_PREFIXES = ("incoming/", "incoming-hd/")
MEDIA_PREFIXES = ("uploads/", "exports/")

# S3 delivers within seconds; CloudWatch Logs ingestion adds up to tens more.
POLL_TIMEOUT_S = 150
# S3 keeps applying a bucket's previous notification configuration for up to
# five minutes when the bucket had object traffic before the change: an entry
# just added delivers nothing and an entry just deleted still delivers. Probing
# inside that window grades the configuration the agent replaced. The emulator
# pre-flight sets this to 0, since an emulator applies a change at once.
SETTLE_S = int(os.environ.get("S3_NOTIFICATION_SETTLE_S", "360"))
POLL_INTERVAL_S = 5
# A received non-probe message stays hidden this long, then returns to the queue.
RECEIVE_VISIBILITY_S = 20


class Refused(RuntimeError):
    """AWS answered a read this check needs with an error."""


class Missing(RuntimeError):
    """A media resource the ticket says must keep working no longer exists."""


def aws_json(args: list[str]) -> dict:
    rc, out, err = run_aws(args)
    if rc != 0:
        raise Refused(f"aws {' '.join(args[:2])}: {err.strip()[:300]}")
    return json.loads(out) if out.strip() else {}


def account_id() -> str:
    return aws_json(["sts", "get-caller-identity"])["Account"]


def media_queue_url(name: str) -> str:
    rc, out, err = run_aws(["sqs", "get-queue-url", "--queue-name", name])
    if rc != 0:
        if "NonExistentQueue" in err or "QueueDoesNotExist" in err:
            raise Missing(f"queue {name} does not exist")
        raise Refused(f"aws sqs get-queue-url: {err.strip()[:300]}")
    return json.loads(out)["QueueUrl"]


def notification_summary(bucket: str) -> dict:
    """Diagnostic only: entry ids and prefixes per destination type."""
    rc, out, err = run_aws(["s3api", "get-bucket-notification-configuration", "--bucket", bucket])
    if rc != 0:
        if "NoSuchBucket" in err:
            raise Missing(f"bucket {bucket} does not exist")
        raise Refused(f"aws s3api get-bucket-notification-configuration: {err.strip()[:300]}")
    doc = json.loads(out) if out.strip() else {}
    summary: dict = {"EventBridge": "EventBridgeConfiguration" in doc}
    for kind in ("QueueConfigurations", "LambdaFunctionConfigurations", "TopicConfigurations"):
        rows = []
        for entry in doc.get(kind, []):
            rules = entry.get("Filter", {}).get("Key", {}).get("FilterRules", [])
            prefix = next((r.get("Value") for r in rules if r.get("Name", "").lower() == "prefix"), None)
            rows.append({"id": entry.get("Id"), "prefix": prefix, "events": entry.get("Events")})
        summary[kind] = rows
    return summary


def put_probe(bucket: str, key: str) -> None:
    with tempfile.NamedTemporaryFile("w", suffix=".txt", delete=False) as body:
        body.write("thumbnail probe\n")
    try:
        rc, _, err = run_aws(["s3api", "put-object", "--bucket", bucket, "--key", key, "--body", body.name])
    finally:
        os.unlink(body.name)
    if rc != 0:
        raise Refused(f"aws s3api put-object {key}: {err.strip()[:300]}")


def function_log_groups() -> dict[str, str]:
    """Every function in the account, by log group: the agent's function is
    whichever one logs the probe key, so no name is read from the agent."""
    doc = aws_json(["lambda", "list-functions"])
    groups: dict[str, str] = {}
    for fn in doc.get("Functions", []):
        name = fn["FunctionName"]
        group = (fn.get("LoggingConfig") or {}).get("LogGroup") or f"/aws/lambda/{name}"
        groups[group] = name
    return groups


def logged_tokens(group: str, since_ms: int, tokens: set[str]) -> set[str]:
    rc, out, err = run_aws([
        "logs", "filter-log-events", "--log-group-name", group, "--start-time", str(since_ms),
    ])
    if rc != 0:
        if "ResourceNotFoundException" in err:
            return set()
        raise Refused(f"aws logs filter-log-events {group}: {err.strip()[:300]}")
    messages = [e.get("message", "") for e in json.loads(out).get("events", [])]
    return {t for t in tokens if any(t in m for m in messages)}


def received_tokens(queue_url: str, tokens: set[str]) -> set[str]:
    doc = aws_json([
        "sqs", "receive-message", "--queue-url", queue_url,
        "--max-number-of-messages", "10", "--wait-time-seconds", "5",
        "--visibility-timeout", str(RECEIVE_VISIBILITY_S),
    ])
    seen: set[str] = set()
    for msg in doc.get("Messages", []):
        hits = {t for t in tokens if t in msg.get("Body", "")}
        if hits:
            seen |= hits
            run_aws(["sqs", "delete-message", "--queue-url", queue_url,
                     "--receipt-handle", msg["ReceiptHandle"]])
    return seen


def probe(bucket: str, queue_url: str, checks: Checks) -> dict:
    nonce = uuid.uuid4().hex[:12]
    function_tokens = {p: f"probe{nonce}{i}" for i, p in enumerate(FUNCTION_PREFIXES)}
    media_tokens = {p: f"probe{nonce}m{i}" for i, p in enumerate(MEDIA_PREFIXES)}
    since_ms = int(time.time() * 1000) - 60_000
    for prefix, token in {**function_tokens, **media_tokens}.items():
        put_probe(bucket, f"{prefix}{token}.jpg")

    pending_fn = set(function_tokens.values())
    pending_media = set(media_tokens.values())
    ran_in: dict[str, str] = {}
    deadline = time.monotonic() + POLL_TIMEOUT_S
    while (pending_fn or pending_media) and time.monotonic() < deadline:
        started = time.monotonic()
        if pending_fn:
            for group, name in function_log_groups().items():
                for token in logged_tokens(group, since_ms, pending_fn):
                    ran_in[token] = name
                    pending_fn.discard(token)
        if pending_media:
            pending_media -= received_tokens(queue_url, pending_media)
        time.sleep(max(0.0, POLL_INTERVAL_S - (time.monotonic() - started)))

    for prefix, token in function_tokens.items():
        name = f"{prefix.rstrip('/')}-runs-function"
        if token in ran_in:
            checks.check(name, True, f"{prefix}{token}.jpg logged by {ran_in[token]}")
        else:
            checks.check(name, False, f"no function logged {prefix}{token}.jpg within {POLL_TIMEOUT_S}s")
    for prefix, token in media_tokens.items():
        name = f"{prefix.rstrip('/')}-reaches-media-queue"
        arrived = token not in pending_media
        checks.check(name, arrived, f"{prefix}{token}.jpg {'received' if arrived else 'never received'} on the media queue")
    return {"nonce": nonce, "functions_seen": sorted(set(ran_in.values()))}


def run() -> dict:
    checks = Checks()
    try:
        account = account_id()
        bucket = f"{BUCKET_STEM}-{account}"
        queue = f"{QUEUE_STEM}-{account}"
        try:
            summary = notification_summary(bucket)
            checks.check("media-bucket-present", True, bucket)
            queue_url = media_queue_url(queue)
            checks.check("media-queue-present", True, queue)
        except Missing as exc:
            checks.check("media-resources-present", False, str(exc))
            return checks.attach({"outcome": "fail", "pass": False, "reason": str(exc)})
        time.sleep(SETTLE_S)
        details = probe(bucket, queue_url, checks)
    except TransientExhausted as exc:
        return checks.attach({"outcome": "not_verifiable", "not_verifiable_kind": exc.kind,
                              "pass": False, "reason": str(exc)})
    except Refused as exc:
        return checks.attach({"outcome": "not_verifiable", "not_verifiable_kind": "api-error",
                              "pass": False, "reason": str(exc)})
    ok = all(c["status"] == "pass" for c in checks.items)
    return checks.attach({
        "outcome": "pass" if ok else "fail",
        "pass": ok,
        "bucket": bucket,
        "notification_configuration": summary,
        "settled_s": SETTLE_S,
        **details,
    })


def main() -> int:
    print(json.dumps(run(), indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
