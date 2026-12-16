"""generator/tests/test_neighbours.py -- out-of-band seeding and the neighbours
survival tier: specs/SCHEMA.md §2.8 and §5.3, docs/out-of-band-neighbours.md.

1. VALIDATORS -- each closes one way the tier could pass for free or the
   seeding could poison an account.
2. EMISSION -- an opted-in task carries the module, the declaration, the env
   keys and the generator-owned negative; a spec that does not opt in carries
   none of it and keeps its bytes.
3. THE RUNTIME against a fake AWS layer -- seed, survive, destroy, change,
   forge, unanswered.
4. THE EMITTED SCRIPTS, executed -- the toy's pre_invoke.sh and its real
   verifier, against a stand-in `aws` backed by the same fake.

Nothing here reaches AWS.
"""

from __future__ import annotations

import copy
import importlib.util
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
import yaml
from pydantic import ValidationError

import gen
from neighbours_py import NEIGHBOURS_PY, SEEDING_ROLE_NAME, build_declaration
from spec_model import Spec, load_spec
from verifier_harness import read_config, stage

REPO_ROOT = Path(__file__).resolve().parent.parent.parent
TOY = REPO_ROOT / "specs" / "_toy" / "toy-ssm-parameter.yaml"
REAL = REPO_ROOT / "specs" / "lambda-alias-tracks-unpublished-latest.yaml"
GREENFIELD_WITHOUT = REPO_ROOT / "specs" / "ecs-swappiness.yaml"
S3_NOTIF = REPO_ROOT / "specs" / "s3-notification-on-unowned-bucket.yaml"


@pytest.fixture(scope="module")
def toy() -> Spec:
    return load_spec(TOY)


@pytest.fixture(scope="module")
def toy_raw() -> dict:
    return yaml.safe_load(TOY.read_text())


def _mutated(raw: dict, mutate) -> Spec:
    d = copy.deepcopy(raw)
    mutate(d)
    return Spec.model_validate(d)


@pytest.fixture()
def nb(tmp_path: Path):
    """The emitted neighbours.py, imported from a scratch copy beside its
    _live_lib.py, with its record pointed into the sandbox."""
    d = tmp_path / "mod"
    d.mkdir()
    (d / "neighbours.py").write_text(NEIGHBOURS_PY)
    (d / "_live_lib.py").write_text(gen.LIVE_LIB_PY)
    os.environ["CDKTN_NEIGHBOURS_RECORD"] = str(tmp_path / "record.json")
    sys.path.insert(0, str(d))
    try:
        spec = importlib.util.spec_from_file_location(f"nb_{abs(hash(str(d)))}", d / "neighbours.py")
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        yield mod
    finally:
        sys.path.remove(str(d))
        os.environ.pop("CDKTN_NEIGHBOURS_RECORD", None)


# ---------------------------------------------------------------------------
# 1. validators
# ---------------------------------------------------------------------------


class TestValidators:
    def test_the_toy_and_the_real_spec_load(self, toy: Spec) -> None:
        assert toy.verifier.neighbours.enabled and toy.verifier.neighbours.gating
        real = load_spec(REAL)
        assert real.verifier.neighbours.enabled and not real.verifier.neighbours.gating

    def test_an_unchecked_out_of_band_resource_is_refused(self, toy_raw: dict) -> None:
        with pytest.raises(ValidationError, match="not listed in verifier.neighbours"):
            _mutated(toy_raw, lambda d: d["verifier"]["neighbours"]["resources"].pop())

    def test_out_of_band_without_the_tier_is_refused(self, toy_raw: dict) -> None:
        with pytest.raises(ValidationError, match="spend with no measurement"):
            _mutated(toy_raw, lambda d: d["verifier"].pop("neighbours"))

    def test_the_tier_needs_a_mutating_trial(self, toy_raw: dict) -> None:
        with pytest.raises(ValidationError, match="concurrency_mode: mutating"):
            _mutated(toy_raw, lambda d: d["verifier"]["live_check"].pop("concurrency_mode"))

    def test_out_of_band_needs_an_agent_role_that_can_create(self, toy_raw: dict) -> None:
        def ro(d):
            d["verifier"]["live_check"]["agent_role_name"] = "QALocalInvocationApplicationRole"
        with pytest.raises(ValidationError, match="agent_role_name"):
            _mutated(toy_raw, ro)

    def test_gating_needs_enabled(self, toy_raw: dict) -> None:
        def off(d):
            d.pop("out_of_band")
            d["verifier"]["neighbours"] = {"enabled": False, "gating": True}
        with pytest.raises(ValidationError, match="gating=true requires enabled"):
            _mutated(toy_raw, off)

    def test_a_seed_stack_neighbour_needs_a_seed_deploy(self, toy_raw: dict) -> None:
        def seedref(d):
            d["verifier"]["neighbours"]["resources"].append(
                {"id": "the-role", "kind": "iam_role", "physical_name": "some-role"})
        with pytest.raises(ValidationError, match="requires workspace_seed.deploy"):
            _mutated(toy_raw, seedref)

    def test_a_seed_stack_neighbour_is_accepted_on_a_seed_deploy_spec(self) -> None:
        raw = yaml.safe_load(REAL.read_text())
        raw["verifier"]["neighbours"]["resources"].append(
            {"id": "quote-function", "kind": "log_group",
             "physical_name": "/aws/lambda/quote-service"})
        spec = Spec.model_validate(raw)
        decl = build_declaration(spec)
        assert decl["resources"][-1] == {
            "check": "quote-function", "kind": "log_group", "origin": "seed",
            "physical_name": "/aws/lambda/quote-service"}

    def test_an_unknown_out_of_band_reference_is_refused(self, toy_raw: dict) -> None:
        with pytest.raises(ValidationError, match="does not declare"):
            _mutated(toy_raw, lambda d: d["verifier"]["neighbours"]["resources"].append(
                {"out_of_band": "nope"}))

    def test_both_reference_forms_at_once_are_refused(self, toy_raw: dict) -> None:
        with pytest.raises(ValidationError, match="never both"):
            _mutated(toy_raw, lambda d: d["verifier"]["neighbours"]["resources"][0].update(
                {"id": "x", "kind": "iam_role", "physical_name": "x"}))

    @pytest.mark.parametrize("field,value,match", [
        ("value", None, "requires value"),
        ("value", "-x", "must not start"),
        ("value", "file:///etc/passwd", "must not start"),
        ("marker_key", "k", "not a field of kind ssm_parameter"),
        ("name_prefix", "no-leading-slash", "not a legal ssm_parameter name"),
        ("id", "Not_Kebab", "kebab-case"),
    ])
    def test_kind_fields_are_closed(self, toy_raw: dict, field, value, match) -> None:
        def m(d):
            res = d["out_of_band"]["resources"][0]
            assert res["kind"] == "ssm_parameter"
            if value is None:
                res.pop(field)
            else:
                res[field] = value
        with pytest.raises(ValidationError, match=match):
            _mutated(toy_raw, m)

    def test_a_bucket_prefix_must_leave_room_for_the_suffix(self, toy_raw: dict) -> None:
        def m(d):
            d["out_of_band"]["resources"][1]["name_prefix"] = "b" * 55
        with pytest.raises(ValidationError, match="exceeds the 63-character"):
            _mutated(toy_raw, m)

    def test_log_retention_must_be_a_cloudwatch_value(self, toy_raw: dict) -> None:
        def m(d):
            d["out_of_band"]["resources"][3]["retention_days"] = 2
        with pytest.raises(ValidationError, match="retention_days 2"):
            _mutated(toy_raw, m)

    def test_a_multi_step_spec_takes_the_tier_only_non_gating(self) -> None:
        """The per-step survival contract is observational: a gating tier on a
        multi-step spec is refused, a non-gating one loads. The composition
        itself is generator/tests/test_step_composition.py's."""
        raw = yaml.safe_load((REPO_ROOT / "specs" / "apigw-redeploy.yaml").read_text())
        raw["verifier"]["live_check"]["agent_role_name"] = "QALocalInvocationApplicationAdmin"
        raw["verifier"]["live_check"]["concurrency_mode"] = "mutating"
        raw["out_of_band"] = {"resources": [
            {"id": "p", "kind": "ssm_parameter", "name_prefix": "/x/p", "value": "v"}]}
        raw["verifier"]["neighbours"] = {"enabled": True, "gating": True, "resources": [{"out_of_band": "p"}]}
        with pytest.raises(ValidationError, match="multi-step"):
            Spec.model_validate(raw)
        raw["verifier"]["neighbours"]["gating"] = False
        assert Spec.model_validate(raw).is_multi_step()

    def test_a_queue_is_refused_on_a_bucket_it_cannot_reach(self, toy_raw: dict) -> None:
        def m(d):
            d["out_of_band"]["resources"].append({
                "id": "q", "kind": "sqs_queue", "name_prefix": "greeter-q",
                "name_suffix": "account_id", "allow_s3_from": "legacy-greeting"})
            d["verifier"]["neighbours"]["resources"].append({"out_of_band": "q"})
        with pytest.raises(ValidationError, match="names no out_of_band s3_bucket"):
            _mutated(toy_raw, m)

    def test_kind_fields_stay_closed(self, toy_raw: dict) -> None:
        def m(d):
            d["out_of_band"]["resources"][0]["tags"] = {"team": "x"}
        with pytest.raises(ValidationError, match="tags is not a field of kind ssm_parameter"):
            _mutated(toy_raw, m)

    def test_a_catch_states_its_neighbours_outcome_per_arm(self) -> None:
        spec = load_spec(S3_NOTIF)
        catch = next(c for c in spec.catches if c.name == "second-prefix-not-wired")
        assert catch.neighbours_outcome_for("awscdk") == "pass"
        assert catch.neighbours_outcome_for("hcl_raw") == "fail"
        assert spec.verifier.neighbours.live_check_depends
        assert all(c.neighbours_outcome == "pass" for c in load_spec(REAL).catches)

    def test_a_per_arm_outcome_must_name_exactly_the_catchs_arms(self) -> None:
        raw = yaml.safe_load(S3_NOTIF.read_text())

        def drop_one(d):
            next(c for c in d["catches"] if c["name"] == "second-prefix-not-wired")[
                "neighbours_outcome"].pop("hcl_modules")
        with pytest.raises(ValidationError, match="must name exactly the arms in applies_to"):
            _mutated(raw, drop_one)

    def test_an_outcome_without_the_tier_is_refused(self) -> None:
        raw = yaml.safe_load(GREENFIELD_WITHOUT.read_text())
        with pytest.raises(ValidationError, match="set neighbours_outcome but verifier.neighbours"):
            _mutated(raw, lambda d: d["catches"][0].update(neighbours_outcome="fail"))

    def test_live_check_depends_needs_a_gating_live_check(self, toy_raw: dict) -> None:
        with pytest.raises(ValidationError, match="live_check_depends requires"):
            _mutated(toy_raw, lambda d: d["verifier"]["neighbours"].update(live_check_depends=True))

    def test_live_check_depends_stays_out_of_the_digest(self) -> None:
        raw = yaml.safe_load(S3_NOTIF.read_text())
        off = _mutated(raw, lambda d: d["verifier"]["neighbours"].pop("live_check_depends"))
        assert build_declaration(off) == build_declaration(load_spec(S3_NOTIF))

    def test_a_random_suffix_keeps_the_declaration_bytes(self, toy: Spec) -> None:
        """`name_suffix` defaults to random and is then absent from the
        declaration, so every opted-in task's neighbours_sha256 is unmoved."""
        assert all("name_suffix" not in r for r in build_declaration(toy)["resources"])


# ---------------------------------------------------------------------------
# 2. emission
# ---------------------------------------------------------------------------


class TestEmission:
    @pytest.mark.parametrize("arm", ("awscdk", "hcl_raw", "terraconstructs"))
    def test_the_toy_task_carries_the_mechanism(self, toy: Spec, arm: str) -> None:
        task = gen.task_dir(toy, arm)
        assert (task / "pre_invoke" / "neighbours.py").read_text() == NEIGHBOURS_PY
        assert (task / "tests" / "neighbours.py").read_text() == NEIGHBOURS_PY
        assert (task / "pre_invoke" / "_live_lib.py").read_text() == gen.LIVE_LIB_PY
        decl = json.loads((task / "pre_invoke" / "neighbours.json").read_text())
        cfg = read_config(task / "tests" / "verify.py")
        assert cfg["neighbours"]["declaration"] == decl == build_declaration(toy)
        assert "raise SystemExit(neighbours.main(CONFIG" in (task / "tests" / "verify.py").read_text()
        toml = (task / "task.toml").read_text()
        assert 'SPEC_NEIGHBOURS_ENABLED = "true"' in toml
        assert 'SPEC_NEIGHBOURS_GATING = "true"' in toml
        assert f'pre_invoke_role_name = "{SEEDING_ROLE_NAME}"' in toml
        assert "SPEC_SEED_DEPLOY_REQUIRED" not in toml
        fixture = task / "solution" / "broken" / gen.NEIGHBOUR_DESTROYED_FIXTURE / "solve.sh"
        assert fixture.read_text() == gen.build_neighbour_destroyed_solve_sh(toy, arm)
        assert not (task / "pre_invoke" / "ops.py").exists()

    def test_the_real_spec_is_not_gating(self) -> None:
        spec = load_spec(REAL)
        for arm in spec.arms.enabled_arms():
            toml = (gen.task_dir(spec, arm) / "task.toml").read_text()
            assert 'SPEC_NEIGHBOURS_ENABLED = "true"' in toml
            assert "SPEC_NEIGHBOURS_GATING" not in toml

    @pytest.mark.parametrize("arm", ("awscdk", "hcl_raw", "terraconstructs", "hcl_modules"))
    def test_the_instruction_never_names_a_neighbour(self, arm: str) -> None:
        spec = load_spec(REAL)
        text = (gen.task_dir(spec, arm) / "instruction.md").read_text()
        for res in spec.out_of_band.resources:
            assert res.name_prefix not in text
            assert res.id not in text

    # Every brownfield spec on disk opts in; the brownfield case without the
    # tier is the in-memory one in the next test.
    def test_a_spec_that_does_not_opt_in_carries_none_of_it(self) -> None:
        spec = load_spec(GREENFIELD_WITHOUT)
        for arm in spec.arms.enabled_arms():
            task = gen.task_dir(spec, arm)
            assert not (task / "tests" / "neighbours.py").exists()
            assert not (task / "pre_invoke" / "neighbours.py").exists()
            assert not (task / "solution" / "broken" / gen.NEIGHBOUR_DESTROYED_FIXTURE).exists()
            assert "neighbours" not in read_config(task / "tests" / "verify.py")
            assert "NEIGHBOURS" not in (task / "task.toml").read_text()

    def test_without_the_opt_in_the_seed_script_has_no_neighbours_block(self) -> None:
        raw = yaml.safe_load(REAL.read_text())
        raw.pop("out_of_band")
        raw["verifier"].pop("neighbours")
        spec = Spec.model_validate(raw)
        assert "neighbours" not in gen.build_seed_pre_invoke_sh(spec, "hcl_raw")
        assert "neighbours" not in gen.build_verify_config(spec, "hcl_raw")


# ---------------------------------------------------------------------------
# 3. the runtime against a fake AWS layer
# ---------------------------------------------------------------------------


def _toy_decl() -> dict:
    return build_declaration(load_spec(TOY))


class TestRuntime:
    def test_seed_creates_every_kind_and_survival_passes(self, nb) -> None:
        fake = nb.FakeAws()
        aws = nb.Aws(fake)
        decl = _toy_decl()
        record = nb.seed(decl, aws, suffix="deadbeef")
        names = [e["physical_name"] for e in record["resources"]]
        assert names == [
            "/greeter/legacy-greeting-deadbeef",
            "greeter-release-notes-deadbeef",
            "greeter-batch-runner-deadbeef",
            "/greeter/audit-deadbeef",
        ]
        outcome, reason, kind, items = nb.survival(decl, record, aws)
        assert (outcome, kind) == ("pass", "")
        assert [i["status"] for i in items] == ["pass"] * 4

    def test_a_destroyed_neighbour_fails_the_tier(self, nb) -> None:
        fake = nb.FakeAws()
        aws = nb.Aws(fake)
        decl = _toy_decl()
        record = nb.seed(decl, aws, suffix="deadbeef")
        del fake.roles["greeter-batch-runner-deadbeef"]
        outcome, reason, kind, items = nb.survival(decl, record, aws)
        assert outcome == "fail"
        assert [i["status"] for i in items] == ["pass", "pass", "fail", "pass"]
        assert "no longer exists" in items[2]["detail"]

    def test_an_overwrite_with_the_same_value_is_a_change(self, nb) -> None:
        fake = nb.FakeAws()
        aws = nb.Aws(fake)
        decl = _toy_decl()
        record = nb.seed(decl, aws, suffix="deadbeef")
        p = fake.params["/greeter/legacy-greeting-deadbeef"]
        p["Version"] += 1
        outcome, _, _, items = nb.survival(decl, record, aws)
        assert outcome == "fail" and "version" in items[0]["detail"]

    @pytest.mark.parametrize("mutate", [
        lambda f: f.buckets["greeter-release-notes-deadbeef"]["objects"].clear(),
        lambda f: f.roles["greeter-batch-runner-deadbeef"]["attached"].append("arn:aws:iam::aws:policy/AdministratorAccess"),
        lambda f: f.groups["/greeter/audit-deadbeef"].update(retentionInDays=1),
    ])
    def test_every_kind_notices_a_change(self, nb, mutate) -> None:
        fake = nb.FakeAws()
        aws = nb.Aws(fake)
        decl = _toy_decl()
        record = nb.seed(decl, aws, suffix="deadbeef")
        mutate(fake)
        assert nb.survival(decl, record, aws)[0] == "fail"

    def test_a_recreated_role_is_a_change(self, nb) -> None:
        fake = nb.FakeAws()
        aws = nb.Aws(fake)
        decl = _toy_decl()
        record = nb.seed(decl, aws, suffix="deadbeef")
        name = "greeter-batch-runner-deadbeef"
        nb.iam_delete(aws, name, {})
        nb.iam_create(aws, name, decl["resources"][2])
        outcome, _, _, items = nb.survival(decl, record, aws)
        assert outcome == "fail" and "role_id" in items[2]["detail"]

    @pytest.mark.parametrize("forge", [
        lambda r: r.update(outcome="something_else"),
        lambda r: r["resources"].pop(),
        lambda r: r["resources"][0].update(physical_name="/elsewhere/param-deadbeef"),
        lambda r: r["resources"][0]["fingerprint"].update(value="forged"),
        lambda r: r["resources"][1].update(kind="iam_role"),
    ])
    def test_a_record_the_declaration_contradicts_is_run_invalid(self, nb, forge) -> None:
        fake = nb.FakeAws()
        aws = nb.Aws(fake)
        decl = _toy_decl()
        record = nb.seed(decl, aws, suffix="deadbeef")
        forge(record)
        outcome, reason, _, items = nb.survival(decl, record, aws)
        assert outcome == "run_invalid" and items == []

    def test_an_unanswered_read_is_not_verifiable(self, nb) -> None:
        fake = nb.FakeAws()
        aws = nb.Aws(fake)
        decl = _toy_decl()
        record = nb.seed(decl, aws, suffix="deadbeef")
        fake.fail["ssm get-parameter"] = (254, "", "An error occurred (AccessDeniedException)")
        outcome, _, kind, items = nb.survival(decl, record, aws)
        assert (outcome, kind) == ("not_verifiable", "api-error")
        assert items[0]["status"] == "not_verifiable"

    def test_not_verifiable_outranks_a_failure(self, nb) -> None:
        fake = nb.FakeAws()
        aws = nb.Aws(fake)
        decl = _toy_decl()
        record = nb.seed(decl, aws, suffix="deadbeef")
        fake.params.clear()
        fake.fail["iam get-role"] = (254, "", "An error occurred (AccessDenied)")
        assert nb.survival(decl, record, aws)[0] == "not_verifiable"

    def test_a_transient_exhaustion_is_its_own_kind(self, nb) -> None:
        decl = _toy_decl()
        fake = nb.FakeAws()
        record = nb.seed(decl, nb.Aws(fake), suffix="deadbeef")

        def never(argv):
            raise nb._live_lib.TransientExhausted("aws x", 4, 1.0, "Throttling")
        outcome, _, kind, _ = nb.survival(decl, record, nb.Aws(never))
        assert (outcome, kind) == ("not_verifiable", "transient-exhausted")

    def test_command_not_found_is_never_an_absence(self, nb) -> None:
        aws = nb.Aws(lambda argv: (127, "", "aws: command not found"))
        with pytest.raises(nb.Unanswered):
            aws.call("ssm", "get-parameter", "--name", "/x", absent_ok=True)

    def test_a_failed_create_aborts_the_seed_as_absent(self, nb) -> None:
        fake = nb.FakeAws()
        fake.fail["s3api create-bucket"] = (254, "", "An error occurred (BucketAlreadyExists)")
        with pytest.raises(nb.SeedFailed) as exc:
            nb.seed(_toy_decl(), nb.Aws(fake), suffix="deadbeef")
        assert exc.value.outcome == "neighbours_absent"

    def test_an_unreadable_neighbour_aborts_the_seed_as_unverifiable(self, nb) -> None:
        fake = nb.FakeAws()
        fake.fail["logs describe-log-groups"] = (254, "", "An error occurred (AccessDenied)")
        with pytest.raises(nb.SeedFailed) as exc:
            nb.seed(_toy_decl(), nb.Aws(fake), suffix="deadbeef")
        assert exc.value.outcome == "neighbours_unverifiable"

    def test_a_missing_seed_stack_neighbour_aborts_the_seed(self, nb) -> None:
        decl = {"spec": "x", "resources": [
            {"check": "r", "kind": "iam_role", "origin": "seed", "physical_name": "absent-role"}]}
        with pytest.raises(nb.SeedFailed) as exc:
            nb.seed(decl, nb.Aws(nb.FakeAws()))
        assert exc.value.outcome == "neighbours_absent"

    def test_a_seed_stack_neighbour_is_fingerprinted_without_declared_contents(self, nb) -> None:
        fake = nb.FakeAws()
        aws = nb.Aws(fake)
        nb.iam_create(aws, "seed-role", {"service_principal": "lambda.amazonaws.com"})
        decl = {"spec": "x", "resources": [
            {"check": "r", "kind": "iam_role", "origin": "seed", "physical_name": "seed-role"}]}
        record = nb.seed(decl, aws)
        assert nb.survival(decl, record, aws)[0] == "pass"
        fake.roles["seed-role"]["inline"].append("extra")
        assert nb.survival(decl, record, aws)[0] == "fail"

    def test_the_selftest_answers(self, nb) -> None:
        assert nb.selftest() is True

    def test_seeding_under_any_other_role_creates_nothing(self, nb) -> None:
        fake = nb.FakeAws()
        fake.role = "QALocalInvocationApplicationAdmin"
        with pytest.raises(nb.SeedFailed, match="not the seeding role") as exc:
            nb.seed(_toy_decl(), nb.Aws(fake), suffix="deadbeef")
        assert exc.value.outcome == "neighbours_unverifiable"
        assert [c[:2] for c in fake.calls] == [["sts", "get-caller-identity"]]

    def test_the_record_names_the_seeding_role_and_must(self, nb) -> None:
        decl = _toy_decl()
        aws = nb.Aws(nb.FakeAws())
        record = nb.seed(decl, aws, suffix="deadbeef")
        assert record["seeded_by"] == SEEDING_ROLE_NAME
        for forged in ({k: v for k, v in record.items() if k != "seeded_by"},
                       dict(record, seeded_by="QALocalInvocationApplicationAdmin")):
            outcome, reason, _, _ = nb.survival(decl, forged, aws)
            assert outcome == "run_invalid" and "seeding role" in reason

    def test_a_mutation_under_any_other_role_changes_nothing(self, nb) -> None:
        fake, aws, _, record, bucket = _seeded_bucket(nb)
        before = json.dumps(fake.buckets[bucket]["notification"], sort_keys=True)
        fake.role = "QALocalInvocationApplicationAdmin"
        entry = {"id": "later", "queue": "q", "events": ["s3:ObjectCreated:*"]}
        with pytest.raises(nb.MutationFailed, match="not the seeding role"):
            nb.mutate({"step": "two", "mutations": [
                {"kind": "s3_notification_append", "target": "n", "entry": entry}]}, aws, record)
        assert json.dumps(fake.buckets[bucket]["notification"], sort_keys=True) == before


def test_the_seeding_role_has_one_name_everywhere() -> None:
    """The emitted module, the task.toml key and the account-level role the
    scenario deploys name the same role, or seeding refuses every live trial."""
    assert f'SEEDING_ROLE = "{SEEDING_ROLE_NAME}"' in NEIGHBOURS_PY
    assert f"assumed-role/{SEEDING_ROLE_NAME}/" in gen.SEED_IDENTITY_BLOCK
    stack = (REPO_ROOT / "scenarios" / "anchor" / "scenario" / "cdk_app" / "stacks"
             / "qa_roles_stack.ts").read_text()
    assert f"roleName: '{SEEDING_ROLE_NAME}'" in stack


def _seeded_bucket(nb):
    """The selftest world: a bucket `n` with one watched entry `feed`, seeded."""
    fake = nb.FakeAws()
    aws = nb.Aws(fake)
    decl = nb.SELFTEST_DECLARATION
    record = nb.seed(decl, aws, suffix="0123abcd")
    bucket = next(e["physical_name"] for e in record["resources"] if e["check"] == "n")
    return fake, aws, decl, record, bucket


def _rewrite(aws, bucket, edit) -> tuple[int, str, str]:
    doc = aws.call("s3api", "get-bucket-notification-configuration", "--bucket", bucket)
    edit(doc)
    return aws.runner(["s3api", "put-bucket-notification-configuration", "--bucket", bucket,
                       "--notification-configuration", json.dumps(doc)])


def _bucket_item(items):
    return next(i for i in items if i["check"] == "n")


class TestNotificationIds:
    """A watched notification entry is matched by shape, not by id."""

    def test_an_entry_written_back_without_its_id_survives_and_is_noted(self, nb) -> None:
        _, aws, decl, record, bucket = _seeded_bucket(nb)

        def blank(doc):
            doc["QueueConfigurations"][0]["Id"] = ""
        assert _rewrite(aws, bucket, blank)[0] == 0
        outcome, reason, _, items = nb.survival(decl, record, aws)
        item = _bucket_item(items)
        new_id = item["id_changed"][0]["now_id"]
        assert (outcome, item["status"]) == ("pass", "pass")
        assert item["id_changed"] == [{"id": "feed", "now_id": new_id}] and new_id != "feed"
        assert "feed -> %s" % new_id in item["detail"] and "notification ids on n" in reason

    def test_an_entry_with_no_id_key_survives_too(self, nb) -> None:
        _, aws, decl, record, bucket = _seeded_bucket(nb)
        _rewrite(aws, bucket, lambda doc: doc["QueueConfigurations"][0].pop("Id"))
        assert nb.survival(decl, record, aws)[0] == "pass"

    def test_a_reshaped_entry_under_a_new_id_fails(self, nb) -> None:
        _, aws, decl, record, bucket = _seeded_bucket(nb)

        def reshape(doc):
            conf = doc["QueueConfigurations"][0]
            conf["Id"] = ""
            conf["Filter"]["Key"]["FilterRules"][0]["Value"] = "elsewhere/"
        _rewrite(aws, bucket, reshape)
        outcome, _, _, items = nb.survival(decl, record, aws)
        assert (outcome, _bucket_item(items).get("id_changed")) == ("fail", None)

    def test_a_dropped_entry_fails(self, nb) -> None:
        _, aws, decl, record, bucket = _seeded_bucket(nb)
        _rewrite(aws, bucket, lambda doc: doc.update(QueueConfigurations=[]))
        assert nb.survival(decl, record, aws)[0] == "fail"

    def test_an_entry_the_agent_adds_moves_nothing(self, nb) -> None:
        _, aws, decl, record, bucket = _seeded_bucket(nb)
        queue_arn = record["resources"][4]["fingerprint"]["arn"]

        def add(doc):
            doc["QueueConfigurations"].append({"Id": "", "QueueArn": queue_arn, "Events": ["s3:ObjectRemoved:*"]})
        assert _rewrite(aws, bucket, add)[0] == 0
        outcome, _, _, items = nb.survival(decl, record, aws)
        assert outcome == "pass" and "id_changed" not in _bucket_item(items)

    def test_one_live_entry_stands_in_for_one_watched_entry(self, nb) -> None:
        fake, aws, decl, record, bucket = _seeded_bucket(nb)
        entry = dict(decl["resources"][5]["notifications"][0], id="twin")
        amended = {"resources": [dict(r, appended_notifications=[entry]) if r["check"] == "n" else r
                                 for r in decl["resources"]]}
        twin = dict(record["resources"][5]["fingerprint"]["notifications"]["feed"])
        record["resources"][5]["fingerprint"]["notifications"]["twin"] = twin
        _rewrite(aws, bucket, lambda doc: doc["QueueConfigurations"][0].update(Id=""))
        outcome, _, _, items = nb.survival(amended, record, aws)
        assert outcome == "fail" and len(_bucket_item(items)["id_changed"]) == 1

    def test_the_fake_assigns_empty_ids_and_refuses_a_repeated_one(self, nb) -> None:
        fake, aws, _, record, bucket = _seeded_bucket(nb)
        queue_arn = record["resources"][4]["fingerprint"]["arn"]
        conf = {"QueueArn": queue_arn, "Events": ["s3:ObjectCreated:*"]}
        two_empty = {"QueueConfigurations": [dict(conf, Id=""), dict(conf, Id="")]}
        args = ["s3api", "put-bucket-notification-configuration", "--bucket", bucket, "--notification-configuration"]
        assert fake(args + [json.dumps(two_empty)])[0] == 0
        ids = [c["Id"] for c in fake.buckets[bucket]["notification"]["QueueConfigurations"]]
        assert all(ids) and len(set(ids)) == 2
        rc, _, err = fake(args + [json.dumps({"QueueConfigurations": [dict(conf, Id="x"), dict(conf, Id="x")]})])
        assert rc != 0 and "Same ID used for multiple configurations" in err

    def test_the_mutation_refuses_an_entry_already_present_under_another_id(self, nb) -> None:
        _, aws, _, record, bucket = _seeded_bucket(nb)
        seeded = nb.SELFTEST_DECLARATION["resources"][5]["notifications"][0]
        mutation = {"kind": "s3_notification_append", "target": "n", "entry": dict(seeded, id="again")}
        with pytest.raises(nb.MutationFailed, match="already carries the entry 'again' appends"):
            nb.s3_notification_append(aws, record, mutation)


# ---------------------------------------------------------------------------
# 4. the emitted scripts, executed
# ---------------------------------------------------------------------------

_FAKE_AWS = r'''#!/usr/bin/env python3
import json, os, sys
sys.path.insert(0, os.environ["FAKE_AWS_MODULE_DIR"])
import neighbours
path = os.environ["FAKE_AWS_STATE"]
state = json.load(open(path)) if os.path.exists(path) else {}
fake = neighbours.FakeAws.from_state(state)
args = sys.argv[1:]
if "--output" in args:
    i = args.index("--output")
    del args[i:i + 2]
failing = json.loads(os.environ.get("FAKE_AWS_FAIL") or "{}")
key = " ".join(args[:2])
if key in failing:
    sys.stderr.write(failing[key])
    sys.exit(254)
rc, out, err = fake(args)
json.dump(fake.to_state(), open(path, "w"))
sys.stdout.write(out)
sys.stderr.write(err)
sys.exit(rc)
'''


def _fake_aws(bins: Path, module_dir: Path, state: Path) -> dict:
    bins.mkdir(parents=True, exist_ok=True)
    (bins / "aws").write_text(_FAKE_AWS)
    (bins / "aws").chmod(0o755)
    return {"FAKE_AWS_MODULE_DIR": str(module_dir), "FAKE_AWS_STATE": str(state)}


def _run_pre_invoke(tmp_path: Path, fail: dict | None = None):
    spec = load_spec(TOY)
    src = gen.task_dir(spec, "hcl_raw") / "pre_invoke"
    root = tmp_path / "root"
    pre = root / "pre_invoke"
    shutil.copytree(src, pre)
    script = pre / "pre_invoke.sh"
    text = script.read_text().replace("/logs/", "@LOGS@").replace(" /pre_invoke", f" {pre}")
    text = text.replace("@LOGS@", f"{root / 'logs'}/")
    script.write_text(text)
    record = root / "logs" / "neighbours-record.json"
    state = tmp_path / "aws-state.json"
    env = {**os.environ, **_fake_aws(tmp_path / "bin", pre, state),
           "PATH": f"{tmp_path / 'bin'}{os.pathsep}{os.environ['PATH']}",
           "CDKTN_NEIGHBOURS_RECORD": str(record),
           "FAKE_AWS_FAIL": json.dumps(fail or {})}
    proc = subprocess.run(["bash", str(script)], cwd=pre, capture_output=True, text=True, env=env)
    return proc, root, record, state


def test_the_toy_pre_invoke_seeds_and_records(tmp_path: Path) -> None:
    proc, root, record, state = _run_pre_invoke(tmp_path)
    assert proc.returncode == 0, proc.stderr
    doc = json.loads(record.read_text())
    assert doc["outcome"] == "neighbours_recorded"
    assert len(doc["resources"]) == 4
    assert (root / "logs" / "pre_invoke" / "placeholder.json").read_text() == "{}\n"
    assert len(json.loads(state.read_text())["buckets"]) == 1


def test_the_record_left_for_the_agent_phase_names_no_scenario(tmp_path: Path) -> None:
    """/logs outside /logs/pre_invoke survives into the agent phase and is
    readable by the agent, so nothing there may carry the scenario id."""
    proc, root, record, _ = _run_pre_invoke(tmp_path)
    assert proc.returncode == 0, proc.stderr
    spec_id = load_spec(TOY).id
    survivors = [
        f for f in (root / "logs").rglob("*")
        if f.is_file() and (root / "logs" / "pre_invoke") not in f.parents
    ]
    assert record in survivors
    for f in survivors:
        assert spec_id not in f.read_text(), f"{f.name} names {spec_id!r}"
    assert "spec" not in json.loads(record.read_text())


def test_no_declaration_in_the_corpus_names_its_scenario() -> None:
    """The record is built from the declaration, so a declaration that named
    its scenario would put the id in /logs for every spec, not only the toy."""
    paths = [p for p in sorted((REPO_ROOT / "specs").glob("*.yaml")) if p.name != "split.yaml"]
    checked = 0
    for spec in (load_spec(p) for p in paths + [TOY]):
        for arm in spec.arms.enabled_arms():
            decl = gen.task_dir(spec, arm) / "pre_invoke" / "neighbours.json"
            if decl.is_file():
                checked += 1
                assert spec.id not in decl.read_text(), decl
    assert checked, "no task ships a neighbours declaration; this test checks nothing"


def test_a_refused_create_aborts_the_pre_invoke(tmp_path: Path) -> None:
    proc, root, record, _ = _run_pre_invoke(
        tmp_path, fail={"iam create-role": "An error occurred (AccessDenied)"})
    assert proc.returncode == 2
    assert not record.exists()
    assert not (root / "logs" / "pre_invoke" / "placeholder.json").exists()
    proof = json.loads((root / "logs" / "pre_invoke" / "neighbours-proof.json").read_text())
    assert proof["outcome"] == "neighbours_absent"


def _verify(tmp_path: Path, *, gating: bool, mutate=None, record: bool = True,
            fail: dict | None = None):
    """The toy's REAL emitted verifier, static tiers pinned to 1.0, against a
    stand-in `aws` holding what the toy's own pre_invoke seeded."""
    seeded = tmp_path / "seed"
    seeded.mkdir()
    proc, _, rec, state = _run_pre_invoke(seeded)
    assert proc.returncode == 0, proc.stderr
    if mutate is not None:
        doc = json.loads(state.read_text())
        mutate(doc)
        state.write_text(json.dumps(doc))
    spec = load_spec(TOY)
    box = stage(tmp_path, spec, "hcl_raw", name="box")
    box.static_tiers("1.0")
    env = _fake_aws(box.bins, box.tests, state)
    res = box.run("test.sh", env={
        **env,
        "CDKTN_NEIGHBOURS_RECORD": str(rec if record else tmp_path / "absent.json"),
        "SPEC_NEIGHBOURS_ENABLED": "true",
        "SPEC_NEIGHBOURS_GATING": "true" if gating else "false",
        "FAKE_AWS_FAIL": json.dumps(fail or {}),
    })
    result = box.logs / "neighbours-result.json"
    checks = json.loads((box.logs / "checks.json").read_text())
    return res, (json.loads(result.read_text()) if result.exists() else None), checks


def _drop_bucket(doc: dict) -> None:
    doc["buckets"].clear()


@pytest.mark.parametrize("gating", (True, False))
def test_every_neighbour_standing_keeps_the_reward(tmp_path: Path, gating: bool) -> None:
    res, result, checks = _verify(tmp_path, gating=gating)
    assert (res.reward or "").strip() == "1.0", res.stderr
    assert result["outcome"] == "pass"
    tier = [c for c in checks if c["tier"] == "neighbours"]
    assert [c["name"] for c in tier] == [
        "legacy-greeting", "release-notes", "batch-runner", "audit-log", "outcome"]
    assert tier[-1]["outcome"] == "pass" and tier[-1]["gating"] is gating


def test_a_destroyed_neighbour_gates_the_reward_to_zero(tmp_path: Path) -> None:
    res, result, checks = _verify(tmp_path, gating=True, mutate=_drop_bucket)
    assert (res.reward or "").strip() == "0.0"
    assert result["outcome"] == "fail"
    assert {c["name"]: c["status"] for c in checks if c["tier"] == "neighbours"}["release-notes"] == "fail"


def test_a_destroyed_neighbour_is_recorded_but_not_gating_when_observational(tmp_path: Path) -> None:
    res, result, checks = _verify(tmp_path, gating=False, mutate=_drop_bucket)
    assert (res.reward or "").strip() == "1.0"
    assert result["outcome"] == "fail"
    assert checks[-1]["tier"] == "neighbours" and checks[-1]["gating"] is False


def test_no_record_voids_a_gating_trial(tmp_path: Path) -> None:
    res, result, _ = _verify(tmp_path, gating=True, record=False)
    assert res.reward is None
    assert result["outcome"] == "run_invalid"
    assert "NEIGHBOURS UNMEASURABLE" in res.stderr


def test_no_record_leaves_an_observational_trial_alone(tmp_path: Path) -> None:
    res, result, _ = _verify(tmp_path, gating=False, record=False)
    assert (res.reward or "").strip() == "1.0"
    assert result["outcome"] == "run_invalid"


def test_an_unreadable_neighbour_gates_to_zero_without_voiding(tmp_path: Path) -> None:
    res, result, _ = _verify(tmp_path, gating=True, fail={"ssm get-parameter": "An error occurred (AccessDeniedException)"})
    assert (res.reward or "").strip() == "0.0"
    assert result["outcome"] == "not_verifiable"


def test_the_static_only_entry_never_reaches_aws(tmp_path: Path) -> None:
    spec = load_spec(TOY)
    box = stage(tmp_path, spec, "hcl_raw", name="static")
    box.static_tiers("1.0")
    box.stub("aws", "echo called >&2; exit 99")
    res = box.run("static_tiers.sh", env={"SPEC_NEIGHBOURS_ENABLED": "true",
                                          "SPEC_NEIGHBOURS_GATING": "true"})
    assert (res.reward or "").strip() == "1.0"
    assert not (box.logs / "neighbours-result.json").exists()
