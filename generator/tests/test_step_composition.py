"""generator/tests/test_step_composition.py -- the mechanisms a multi-step spec
composes with: a brownfield seed deploy under `steps:`, out-of-band resources
and the per-step survival tier, step-level out-of-band mutations, and
cross-step receipts (specs/SCHEMA.md §2.6, §2.7.1, §2.8, §5.3).

The spec under test is built here from named-resource-replacement (brownfield,
seed deploy, hand-authored live check, neighbours) by adding two steps, a queue
and a notification-bearing bucket. It is never a scenario: it is generated
into a scratch tasks/ and oracles/ tree and nowhere else.

1. VALIDATORS -- one test per refusal.
2. EMISSION -- what each step's directories carry, and what they must not.
3. THE RUNTIME, executed -- the step pre_invoke against a stand-in `aws`, then
   each step's real verifier.

Nothing here reaches AWS.
"""

from __future__ import annotations

import copy
import hashlib
import importlib.util
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import gen
import pytest
import yaml
from neighbours_py import NEIGHBOURS_PY
from pydantic import ValidationError
from spec_model import Spec
from step_guard_py import STEP_GUARD_PY
from test_neighbours import _FAKE_AWS
from verifier_harness import read_config, stage

REPO_ROOT = Path(__file__).resolve().parent.parent.parent
BASE = REPO_ROOT / "specs" / "named-resource-replacement.yaml"
SPEC_ID = "composed-brownfield-steps"
FIRST, SECOND = "01-rename", "02-follow-up"
# Distinctive so a leak into step 1's surfaces cannot hide behind a common word.
LATE_ENTRY = "late-ledger-feed"
LATE_PREFIX = "ledger-exports/"

PASSING_WRITER = (
    "import json, step_guard\n"
    "step_guard.write_receipt({'group_id': 'sg-0123'})\n"
    "print(json.dumps({'outcome': 'pass'}))\n"
)
PASSING_SILENT = "import json\nprint(json.dumps({'outcome': 'pass'}))\n"
FAILING_SILENT = "import json\nprint(json.dumps({'outcome': 'fail', 'reason': 'not deployed'}))\n"
READER = (
    "import json, step_guard\n"
    f"facts = step_guard.read_receipt({FIRST!r})\n"
    "ok = facts == {'group_id': 'sg-0123'}\n"
    "print(json.dumps({'outcome': 'pass' if ok else 'fail'}))\n"
)


def composed_raw() -> dict:
    raw = copy.deepcopy(yaml.safe_load(BASE.read_text()))
    raw["id"] = SPEC_ID
    raw["out_of_band"]["resources"] += [
        {"id": "ingest-queue", "kind": "sqs_queue", "name_prefix": "harbrook-ingest",
         "name_suffix": "account_id", "allow_s3_from": "upload-bucket"},
        {"id": "upload-bucket", "kind": "s3_bucket", "name_prefix": "harbrook-uploads",
         "name_suffix": "account_id", "marker_key": "README.txt",
         "marker_body": "Uploads land here.", "tags": {"team": "media"},
         "notifications": [{"id": "ingest", "queue": "ingest-queue",
                            "events": ["s3:ObjectCreated:*"], "filter_prefix": "uploads/"}]},
    ]
    raw["verifier"]["neighbours"]["resources"] += [
        {"out_of_band": "ingest-queue"}, {"out_of_band": "upload-bucket"},
    ]
    lang = {a: {"language_line": v["language_line"]}
            for a, v in raw["instruction"]["per_arm"].items() if "language_line" in v}
    first_asserts = [a["name"] for a in raw["oracle"]["structural_asserts"]][:2]
    raw["steps"] = [
        {"name": FIRST,
         "instruction": {"shared_body": raw["instruction"]["shared_body"], "per_arm": lang},
         "oracle": {"structural_asserts": first_asserts, "receipts": {"write": True}}},
        {"name": SECOND,
         "instruction": {"shared_body": "Keep the network serving as it is now.\n", "per_arm": lang},
         "pre_invoke": {"out_of_band_mutations": [
             {"kind": "s3_notification_append", "target": "upload-bucket",
              "entry": {"id": LATE_ENTRY, "queue": "ingest-queue",
                        "events": ["s3:ObjectCreated:*"], "filter_prefix": LATE_PREFIX}}]},
         "oracle": {"receipts": {"read": [FIRST]}}},
    ]
    return raw


def _spec(mutate=None) -> Spec:
    raw = composed_raw()
    if mutate is not None:
        mutate(raw)
    return Spec.model_validate(raw)


@pytest.fixture(scope="module")
def spec() -> Spec:
    return _spec()


@pytest.fixture
def scratch_tree(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, spec: Spec) -> Path:
    """gen's tasks/ and oracles/ pointed at a scratch copy, the composed spec's
    oracles being named-resource-replacement's."""
    oracles = tmp_path / "oracles"
    shutil.copytree(REPO_ROOT / "oracles", oracles, ignore=shutil.ignore_patterns("__pycache__"))
    for sub in [oracles, *[p for p in oracles.iterdir() if p.is_dir()]]:
        src = sub / "named-resource-replacement"
        if src.is_dir():
            shutil.copytree(src, sub / SPEC_ID)
    monkeypatch.setattr(gen, "TASKS_DIR", tmp_path / "tasks")
    monkeypatch.setattr(gen, "ORACLES_DIR", oracles)
    return tmp_path


def _generate(spec: Spec, arm: str, live_check: str = PASSING_WRITER) -> Path:
    task = gen.task_dir(spec, arm)
    for step in spec.steps or []:
        p = task / "steps" / step.name / "tests" / "live_check.py"
        if not p.exists():
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(live_check)
    gen.generate_arm(spec, arm)
    return task


# ---------------------------------------------------------------------------
# 1. validators
# ---------------------------------------------------------------------------


def _refused(mutate, match: str) -> None:
    with pytest.raises(ValidationError, match=match):
        _spec(mutate)


class TestValidators:
    def test_the_composed_spec_loads(self, spec: Spec) -> None:
        assert spec.is_multi_step() and spec.is_brownfield()
        assert spec.verifier.neighbours.enabled and not spec.verifier.neighbours.gating

    def test_a_gating_neighbours_tier_is_refused_on_steps(self) -> None:
        _refused(lambda r: r["verifier"]["neighbours"].update(gating=True), "gating is not supported")

    def test_a_mutation_on_the_first_step_is_refused(self) -> None:
        def m(r):
            r["steps"][0]["pre_invoke"] = r["steps"][1]["pre_invoke"]
        _refused(m, "FIRST step")

    def test_a_mutation_target_must_be_a_bucket(self) -> None:
        _refused(lambda r: r["steps"][1]["pre_invoke"]["out_of_band_mutations"][0].update(
            target="ingest-queue"), "not an out_of_band s3_bucket")

    def test_a_mutation_target_must_carry_notifications(self) -> None:
        def m(r):
            bucket = r["out_of_band"]["resources"][-1]
            bucket.pop("notifications")
            bucket["name_suffix"] = "account_id"
        _refused(m, "declares no notifications")

    def test_an_appended_id_must_be_new(self) -> None:
        _refused(lambda r: r["steps"][1]["pre_invoke"]["out_of_band_mutations"][0]["entry"].update(
            id="ingest"), "already")

    def test_a_queue_must_admit_the_bucket(self) -> None:
        def m(r):
            r["out_of_band"]["resources"].insert(-1, {
                "id": "other-bucket", "kind": "s3_bucket", "name_prefix": "harbrook-other",
                "marker_key": "a", "marker_body": "b"})
            r["verifier"]["neighbours"]["resources"].insert(-2, {"out_of_band": "other-bucket"})
            queue = next(x for x in r["out_of_band"]["resources"] if x["id"] == "ingest-queue")
            queue["allow_s3_from"] = "other-bucket"
        _refused(m, "policy admits S3 from")

    def test_a_queue_is_named_by_account(self) -> None:
        _refused(lambda r: r["out_of_band"]["resources"][-2].update(name_suffix="random"),
                 "name_suffix")

    def test_seeding_order_puts_the_queue_first(self) -> None:
        def m(r):
            refs = r["verifier"]["neighbours"]["resources"]
            refs[-1], refs[-2] = refs[-2], refs[-1]
        _refused(m, "queue must come first")

    def test_a_receipt_read_needs_an_earlier_writer(self) -> None:
        _refused(lambda r: r["steps"][0]["oracle"].pop("receipts"), "not an earlier step")

    def test_a_written_receipt_needs_a_reader(self) -> None:
        _refused(lambda r: r["steps"][1]["oracle"].pop("receipts"), "no later step reads")

    def test_receipts_need_the_live_check(self) -> None:
        _refused(lambda r: r["steps"][0]["oracle"].update(live_check={"enabled": False}),
                 "live check enabled")

    def test_an_empty_receipts_block_is_refused(self) -> None:
        _refused(lambda r: r["steps"][0]["oracle"].update(receipts={}), "neither write nor read")


# ---------------------------------------------------------------------------
# 2. emission
# ---------------------------------------------------------------------------


def _agent_readable_before_step_two(task: Path) -> list[Path]:
    """Every file an agent can read before step 2's pre_invoke: the image,
    the task-level pre_invoke's outputs' source, and step 1's own dirs."""
    roots = [task / "environment", task / "tests", task / "pre_invoke", task / "steps" / FIRST]
    return [p for r in roots if r.is_dir() for p in r.rglob("*") if p.is_file()]


@pytest.mark.parametrize("arm", ["hcl_raw", "awscdk", "terraconstructs", "hcl_modules"])
def test_the_layout(scratch_tree: Path, spec: Spec, arm: str) -> None:
    task = _generate(spec, arm)
    # The seed deploy and the seeding share the task-level pre_invoke.
    pre = task / "pre_invoke"
    assert (pre / "pre_invoke.sh").is_file() and (pre / "neighbours.json").is_file()
    toml = (task / "task.toml").read_text()
    assert 'SPEC_SEED_DEPLOY_REQUIRED = "true", SPEC_NEIGHBOURS_ENABLED = "true"' in toml
    assert "SPEC_NEIGHBOURS_GATING" not in toml
    # The do-nothing negative is generated for the multi-step brownfield form too.
    assert (task / "solution" / "broken" / "seed-unchanged" / "solve.sh").is_file()
    assert (task / "solution" / "broken" / "neighbour-destroyed" / "solve.sh").is_file()
    # Every step's verifier carries the survival module; only guarded steps the guard.
    for name in (FIRST, SECOND):
        tests = task / "steps" / name / "tests"
        assert (tests / "neighbours.py").read_text() == NEIGHBOURS_PY
        assert (tests / "_live_lib.py").is_file()
        assert (tests / "step_guard.py").read_text() == STEP_GUARD_PY
        assert "import step_guard" in (tests / "verify.py").read_text()
    # Step 1 runs no harness action; step 2 its own module copy and declaration.
    assert not (task / "steps" / FIRST / "pre_invoke").exists()
    step2 = task / "steps" / SECOND / "pre_invoke"
    assert (step2 / "neighbours.py").read_text() == NEIGHBOURS_PY
    doc = json.loads((step2 / "mutations.json").read_text())
    assert doc["step"] == SECOND and doc["mutations"][0]["entry"]["id"] == LATE_ENTRY
    script = step2 / "pre_invoke.sh"
    assert subprocess.run(["bash", "-n", str(script)], check=False).returncode == 0
    assert "neighbours.py mutate /pre_invoke/mutations.json" in script.read_text()
    assert "/logs/pre_invoke/placeholder.json" in script.read_text()


def test_nothing_from_step_two_is_readable_before_it(scratch_tree: Path, spec: Spec) -> None:
    task = _generate(spec, "hcl_raw")
    for path in _agent_readable_before_step_two(task):
        text = path.read_text(errors="ignore")
        for word in (LATE_ENTRY, LATE_PREFIX, SECOND):
            assert word not in text, f"{path.relative_to(task)} names {word!r}"


def test_each_step_watches_what_exists_by_then(scratch_tree: Path, spec: Spec) -> None:
    task = _generate(spec, "hcl_raw")

    def bucket(step: str) -> dict:
        decl = read_config(task / "steps" / step / "tests" / "verify.py")["neighbours"]["declaration"]
        return next(r for r in decl["resources"] if r["check"] == "upload-bucket")

    assert "appended_notifications" not in bucket(FIRST)
    assert [n["id"] for n in bucket(SECOND)["appended_notifications"]] == [LATE_ENTRY]
    seeded = json.loads((task / "pre_invoke" / "neighbours.json").read_text())
    assert bucket(FIRST) == next(r for r in seeded["resources"] if r["check"] == "upload-bucket")
    guard = read_config(task / "steps" / SECOND / "tests" / "verify.py")["step_guard"]
    digest = hashlib.sha256((task / "steps" / SECOND / "pre_invoke" / "mutations.json").read_bytes())
    assert guard == {"step": SECOND, "receipts_write": False, "receipts_read": [FIRST],
                     "mutations_sha256": digest.hexdigest()}


def test_dropping_the_mechanisms_removes_their_files(scratch_tree: Path, spec: Spec) -> None:
    task = _generate(spec, "hcl_raw")

    def strip(r):
        r["steps"][1]["pre_invoke"] = {"deploy_prior": True}
        for s in r["steps"]:
            s["oracle"].pop("receipts")
    gen.generate_arm(_spec(strip), "hcl_raw")
    for name in (FIRST, SECOND):
        assert not (task / "steps" / name / "tests" / "step_guard.py").exists()
        assert "import neighbours" in (task / "steps" / name / "tests" / "verify.py").read_text()
    step2 = task / "steps" / SECOND / "pre_invoke"
    assert sorted(p.name for p in step2.iterdir()) == ["pre_invoke.sh"]
    # A hand-authored live check is never touched.
    assert (task / "steps" / FIRST / "tests" / "live_check.py").read_text() == PASSING_WRITER


def test_an_existing_deploy_prior_script_keeps_its_bytes(spec: Spec) -> None:
    """The mutation script is a separate builder: a step with deploy_prior
    alone still gets the script every shipped multi-step task carries."""
    raw = composed_raw()
    raw["steps"][1]["pre_invoke"] = {"deploy_prior": True}
    plain = Spec.model_validate(raw)
    text = gen.build_step_pre_invoke_sh(plain, "hcl_raw", plain.steps[1])
    assert "mutate" not in text and "cd /app/project" in text
    both = copy.deepcopy(composed_raw())
    both["steps"][1]["pre_invoke"]["deploy_prior"] = True
    composed = Spec.model_validate(both)
    text = gen.build_step_pre_invoke_sh(composed, "hcl_raw", composed.steps[1])
    assert text.index("cd /app/project") < text.index("neighbours.py mutate")


# ---------------------------------------------------------------------------
# 3. the runtime, executed
# ---------------------------------------------------------------------------


def _import(path: Path, name: str):
    sys.path.insert(0, str(path.parent))
    try:
        mod_spec = importlib.util.spec_from_file_location(name, path)
        mod = importlib.util.module_from_spec(mod_spec)
        mod_spec.loader.exec_module(mod)
        return mod
    finally:
        sys.path.remove(str(path.parent))


class World:
    """One container's /logs and one fake account, shared by every phase."""

    def __init__(self, tmp: Path, task: Path):
        self.tmp, self.task = tmp, task
        self.logs = tmp / "logs"
        self.logs.mkdir()
        self.record = self.logs / "neighbours-record.json"
        self.state = tmp / "aws-state.json"
        self.mod_dir = task / "pre_invoke"
        self.bin = tmp / "fake-bin"
        self.bin.mkdir()
        (self.bin / "aws").write_text(_FAKE_AWS)
        (self.bin / "aws").chmod(0o755)
        self.env = {
            "FAKE_AWS_MODULE_DIR": str(self.mod_dir),
            "FAKE_AWS_STATE": str(self.state),
            "CDKTN_NEIGHBOURS_RECORD": str(self.record),
            "CDKTN_STEP_RECEIPTS_DIR": str(self.logs / "step-receipts"),
        }

    def seed(self) -> None:
        """What the task-level pre_invoke's seeding leaves: the record, and the
        fake account holding the resources."""
        nb = _import(self.mod_dir / "neighbours.py", f"nb_seed_{abs(hash(str(self.tmp)))}")
        fake = nb.FakeAws()
        decl = json.loads((self.mod_dir / "neighbours.json").read_text())
        record = nb.seed(decl, nb.Aws(fake), suffix="0123abcd")
        self.record.write_text(json.dumps(record))
        self.state.write_text(json.dumps(fake.to_state()))

    def bucket(self) -> dict:
        return next(b for n, b in json.loads(self.state.read_text())["buckets"].items()
                    if n.startswith("harbrook-uploads-"))

    def step_pre_invoke(self, step: str) -> subprocess.CompletedProcess:
        src = self.task / "steps" / step / "pre_invoke"
        pre = self.tmp / f"pre_invoke-{step}"
        shutil.copytree(src, pre)
        script = pre / "pre_invoke.sh"
        text = script.read_text().replace("/logs/", "@LOGS@").replace(" /pre_invoke/", f" {pre}/")
        text = text.replace("@LOGS@", f"{self.logs}/")
        script.write_text(text)
        env = {**os.environ, **self.env, "PATH": f"{self.bin}{os.pathsep}{os.environ['PATH']}"}
        return subprocess.run(["bash", str(script)], cwd=pre, capture_output=True, text=True, env=env, check=False)

    def verify(self, spec: Spec, step_name: str, live_check: str):
        step = next(s for s in spec.steps or [] if s.name == step_name)
        box = stage(self.tmp, spec, "hcl_raw", step, name=f"verify-{step_name}", live_check=live_check)
        box.static_tiers("1.0")
        box.seed_receipt(outcome="seed_deployed", state_identity="serial-1")
        shutil.copy(self.bin / "aws", box.bins / "aws")
        env = {**self.env, "FAKE_AWS_MODULE_DIR": str(box.tests),
               "SPEC_SEED_DEPLOY_REQUIRED": "true", "SPEC_NEIGHBOURS_ENABLED": "true",
               "SPEC_LIVE_CHECK_ENABLED": "true", "SPEC_LIVE_CHECK_GATING": "true"}
        return box, box.run("test.sh", env=env)


@pytest.fixture
def world(scratch_tree: Path, spec: Spec, tmp_path: Path) -> World:
    task = _generate(spec, "hcl_raw")
    (tmp_path / "world").mkdir()
    w = World(tmp_path / "world", task)
    w.seed()
    return w


def test_the_seeded_bucket_carries_its_notification(world: World) -> None:
    ids = [c["Id"] for c in world.bucket()["notification"]["QueueConfigurations"]]
    assert ids == ["ingest"]
    record = json.loads(world.record.read_text())
    names = {r["check"]: r["physical_name"] for r in record["resources"]}
    assert names["upload-bucket"] == "harbrook-uploads-123456789012"
    assert names["ingest-queue"] == "harbrook-ingest-123456789012"


def test_the_whole_arc(world: World, spec: Spec) -> None:
    _, step1 = world.verify(spec, FIRST, PASSING_WRITER)
    assert step1.reward == "1.0\n", step1.stderr
    assert step1.result_json("neighbours-result.json")["outcome"] == "pass"
    assert (step1.logs / "step-receipt.json").is_file()

    proc = world.step_pre_invoke(SECOND)
    assert proc.returncode == 0, proc.stderr
    receipt = json.loads((world.logs / "step-receipts" / f"{SECOND}-pre-invoke.json").read_text())
    digest = hashlib.sha256((world.task / "steps" / SECOND / "pre_invoke" / "mutations.json").read_bytes())
    # A digest, never the mutation: step 2's agent can read /logs.
    assert receipt == {"outcome": "applied", "step": SECOND, "declaration_sha256": digest.hexdigest()}
    assert (world.logs / "pre_invoke" / "placeholder.json").is_file()
    ids = [c["Id"] for c in world.bucket()["notification"]["QueueConfigurations"]]
    assert ids == ["ingest", LATE_ENTRY]

    _, step2 = world.verify(spec, SECOND, READER)
    assert step2.reward == "1.0\n", step2.stderr
    assert step2.result_json("neighbours-result.json")["outcome"] == "pass"


def test_a_deploy_that_drops_the_appended_entry_fails_survival(world: World, spec: Spec) -> None:
    world.verify(spec, FIRST, PASSING_WRITER)
    assert world.step_pre_invoke(SECOND).returncode == 0
    state = json.loads(world.state.read_text())
    for b in state["buckets"].values():
        if b.get("notification"):
            b["notification"]["QueueConfigurations"] = b["notification"]["QueueConfigurations"][:1]
    world.state.write_text(json.dumps(state))
    _, step2 = world.verify(spec, SECOND, READER)
    # Observational on a multi-step spec: the reward stands, the tier says fail.
    assert step2.reward == "1.0\n"
    nb = step2.result_json("neighbours-result.json")
    assert nb["outcome"] == "fail" and "upload-bucket" in nb["reason"]


def test_the_mutation_preserves_whatever_step_one_left(world: World) -> None:
    state = json.loads(world.state.read_text())
    bucket = next(b for b in state["buckets"].values() if b.get("notification"))
    agent = dict(bucket["notification"]["QueueConfigurations"][0], Id="agent-owned")
    bucket["notification"]["QueueConfigurations"].append(agent)
    world.state.write_text(json.dumps(state))
    assert world.step_pre_invoke(SECOND).returncode == 0
    ids = [c["Id"] for c in world.bucket()["notification"]["QueueConfigurations"]]
    assert ids == ["ingest", "agent-owned", LATE_ENTRY]


def test_a_mutation_that_finds_its_id_present_aborts_the_step(world: World) -> None:
    state = json.loads(world.state.read_text())
    bucket = next(b for b in state["buckets"].values() if b.get("notification"))
    clash = dict(bucket["notification"]["QueueConfigurations"][0], Id=LATE_ENTRY)
    bucket["notification"]["QueueConfigurations"].append(clash)
    world.state.write_text(json.dumps(state))
    proc = world.step_pre_invoke(SECOND)
    assert proc.returncode == 2
    assert not (world.logs / "step-receipts").exists()
    assert not (world.logs / "pre_invoke" / "placeholder.json").exists()
    proof = json.loads((world.logs / "pre_invoke" / "mutation-proof.json").read_text())
    assert proof["outcome"] == "mutation_absent"


def test_an_unanswered_mutation_is_unverifiable(world: World) -> None:
    world.env["FAKE_AWS_FAIL"] = json.dumps({"s3api get-bucket-notification-configuration": "throttled"})
    proc = world.step_pre_invoke(SECOND)
    assert proc.returncode == 3, proc.stderr


def test_step_two_refuses_to_grade_without_the_mutation_receipt(world: World, spec: Spec) -> None:
    world.verify(spec, FIRST, PASSING_WRITER)
    _, step2 = world.verify(spec, SECOND, READER)
    assert step2.reward is None
    assert "PRE-INVOKE ACTION UNPROVEN" in step2.stdout + step2.stderr


def test_step_two_refuses_to_grade_without_step_ones_receipt(world: World, spec: Spec) -> None:
    assert world.step_pre_invoke(SECOND).returncode == 0
    _, step2 = world.verify(spec, SECOND, READER)
    assert step2.reward is None
    assert "STEP RECEIPT MISSING" in step2.stdout + step2.stderr


def test_a_passing_live_check_that_writes_no_receipt_voids(world: World, spec: Spec) -> None:
    _, step1 = world.verify(spec, FIRST, PASSING_SILENT)
    assert step1.reward is None
    assert "STEP RECEIPT NOT WRITTEN" in step1.stdout + step1.stderr


def test_a_failing_live_check_scores_zero_and_leaves_no_receipt(world: World, spec: Spec) -> None:
    receipts = world.logs / "step-receipts"
    receipts.mkdir()
    (receipts / f"{FIRST}.json").write_text(json.dumps(
        {"outcome": "recorded", "step": FIRST, "facts": {"stale": True}}))
    _, step1 = world.verify(spec, FIRST, FAILING_SILENT)
    assert step1.reward == "0.0\n"
    assert not (receipts / f"{FIRST}.json").exists()


def test_the_static_entry_is_untouched_by_the_guard(world: World, spec: Spec) -> None:
    """solve.sh fixtures and the offline gates run --static-only, which never
    reads a receipt."""
    box, _ = world.verify(spec, SECOND, READER)
    static = box.run("static_tiers.sh", env={})
    assert static.reward == "1.0\n", static.stderr
