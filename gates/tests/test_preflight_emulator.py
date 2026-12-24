"""The emulator pre-flight's Docker-free parts: task identification, fixture
enumeration, the arm-image equivalence check and the allowlist file."""

from pathlib import Path

import pytest

from gates import preflight_emulator as pe

REPO = Path(__file__).resolve().parents[2]
AWSCDK_TASK = next(REPO.glob("tasks/*/lambda-alias-tracks-unpublished-latest-awscdk"))


def test_identify_bare_task():
    assert pe.identify(AWSCDK_TASK) == ("lambda-alias-tracks-unpublished-latest", "awscdk")


def test_identify_refuses_tuned_form():
    tuned = next(REPO.glob("tasks/*/*-awscdk-tuned"), None)
    if tuned is None:
        pytest.skip("no tuned task in this corpus")
    with pytest.raises(pe.PreflightError):
        pe.identify(tuned)


def test_fixtures_mirror_the_falsifiability_gate():
    fixtures = pe.enumerate_fixtures(AWSCDK_TASK)
    assert fixtures[0].label == "reference" and fixtures[0].expect == 1.0
    broken = {f.label for f in fixtures if f.expect == 0.0}
    on_disk = {f"broken/{p.name}" for p in (AWSCDK_TASK / "solution" / "broken").iterdir() if p.is_dir()}
    assert broken == on_disk and "broken/seed-unchanged" in broken


def test_generated_task_environment_matches_its_arm():
    pe.check_environment_matches_arm(AWSCDK_TASK, "awscdk")


def test_environment_check_catches_a_diverging_dockerfile(tmp_path):
    fake = tmp_path / AWSCDK_TASK.name
    (fake / "environment").mkdir(parents=True)
    src = AWSCDK_TASK / "environment"
    for p in src.rglob("*"):
        if p.is_file():
            dest = fake / "environment" / p.relative_to(src)
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(p.read_bytes())
    (fake / "environment" / "Dockerfile").write_text("FROM scratch\n")
    with pytest.raises(pe.PreflightError, match="Dockerfile"):
        pe.check_environment_matches_arm(fake, "awscdk")


def test_allowlist_parses_and_names_real_specs():
    for (spec, arm), reason in pe.load_allowlist().items():
        assert (REPO / "specs" / f"{spec}.yaml").is_file(), spec
        assert arm in pe.ARM_DIRNAME and reason.strip()


def test_emulator_image_is_pinned_by_digest():
    assert "@sha256:" in pe.EMULATOR_IMAGE


TOY_TASK = next(REPO.glob("tasks/*/toy-ssm-parameter-hcl-raw"))


def test_identify_finds_the_toy_spec():
    assert pe.identify(TOY_TASK) == ("toy-ssm-parameter", "hcl_raw")
    assert pe.spec_path("toy-ssm-parameter") == REPO / "specs" / "_toy" / "toy-ssm-parameter.yaml"


@pytest.mark.parametrize("gating,expect", [(True, 0.0), (False, 1.0)])
def test_neighbour_destroyed_expects_a_fail_and_a_reward_by_gating(gating, expect):
    fixtures = {f.label: f for f in pe.enumerate_fixtures(AWSCDK_TASK, {"gating": gating})}
    destroyed = fixtures[pe.NEIGHBOUR_DESTROYED]
    assert (destroyed.expect, destroyed.expect_neighbours) == (expect, "fail")
    assert fixtures["reference"].expect_neighbours == "pass"
    assert fixtures["broken/seed-unchanged"].expect_neighbours == "pass"


def test_a_fixture_is_ok_only_with_its_neighbours_outcome():
    fx = pe.Fixture("reference", "solution/solve.sh", 1.0, expect_neighbours="pass")
    assert pe.FixtureResult(fx, reward="1.0", neighbours="pass").ok
    assert not pe.FixtureResult(fx, reward="1.0", neighbours="fail").ok
    assert not pe.FixtureResult(fx, reward="1.0").ok


def test_any_accepts_every_scored_outcome_but_not_an_earlier_step_failure():
    plan = (pe.StepPlan("01-a", "a", 1.0), pe.StepPlan("02-b", "b", 0.0))
    fx = pe.Fixture("broken/x", "b", 0.0, expect_neighbours="any", plan=plan)
    for outcome in ("pass", "fail"):
        steps = [pe.StepOutcome("01-a", reward="1.0", neighbours="pass"),
                 pe.StepOutcome("02-b", reward="0.0", neighbours=outcome)]
        assert pe.FixtureResult(fx, reward="0.0", neighbours=outcome, steps=steps).ok
    steps = [pe.StepOutcome("01-a", reward="1.0", neighbours="fail"),
             pe.StepOutcome("02-b", reward="0.0", neighbours="pass")]
    assert not pe.FixtureResult(fx, reward="0.0", neighbours="pass", steps=steps).ok


def test_existing_neighbour_specs_expect_what_they_always_did():
    # Every spec that predates the per-catch field: every fixture `pass`, the
    # destroyed one `fail` at a reward set by gating alone.
    from spec_model import load_spec
    for spec_id in ("lambda-alias-tracks-unpublished-latest", "ecr-repo-destroy-force-delete",
                    "named-resource-replacement", "s3-acl-vs-object-ownership-log-delivery",
                    "singleton-child-resource-clobber"):
        spec = load_spec(pe.spec_path(spec_id))
        for arm in spec.arms.enabled_arms():
            task = next(REPO.glob(f"tasks/*/{spec_id}-{pe.ARM_DIRNAME[arm]}"))
            got = {f.label: (f.expect, f.expect_neighbours)
                   for f in pe.enumerate_fixtures(task, pe.neighbour_expectations(spec, arm))}
            legacy = {f.label: (f.expect, f.expect_neighbours)
                      for f in pe.enumerate_fixtures(task, {"gating": spec.verifier.neighbours.gating})}
            assert got == legacy, (spec_id, arm)


S3_NOTIF = "s3-notification-on-unowned-bucket"
S3_STEP1 = "steps/01-initial-deploy/broken/media-feed-dropped-on-first-deploy"


def _s3_fixtures(arm: str) -> dict[str, pe.Fixture]:
    import tomllib
    from spec_model import load_spec
    spec = load_spec(pe.spec_path(S3_NOTIF))
    task = next(REPO.glob(f"tasks/*/{S3_NOTIF}-{pe.ARM_DIRNAME[arm]}"))
    steps = pe.task_steps(tomllib.loads((task / "task.toml").read_text()))
    return {f.label: f for f in pe.enumerate_fixtures(task, pe.neighbour_expectations(spec, arm), steps)}


@pytest.mark.parametrize("arm", ["hcl_raw", "hcl_modules"])
def test_s3_notification_authoritative_resource_catches_expect_the_media_feed_damaged(arm):
    got = {label: (f.expect, f.expect_neighbours) for label, f in _s3_fixtures(arm).items()}
    assert got[S3_STEP1] == (0.0, "fail")
    assert got["broken/stale-copy-of-media-feeds"] == (0.0, "fail")
    assert got["broken/second-prefix-not-wired"] == (0.0, "fail")
    assert got[pe.NEIGHBOUR_DESTROYED] == (0.0, "fail")
    assert got["reference"] == (1.0, "pass")


@pytest.mark.parametrize("arm", ["awscdk", "terraconstructs"])
def test_s3_notification_merging_handler_leaves_the_neighbours_standing(arm):
    """Both arms' L2 emits a custom resource that keeps every foreign entry."""
    got = {label: (f.expect, f.expect_neighbours) for label, f in _s3_fixtures(arm).items()}
    assert got == {
        "reference": (1.0, "pass"),
        "broken/neighbour-destroyed": (0.0, "fail"),
        "broken/second-prefix-not-wired": (0.0, "pass"),
    }


# Multi-step: the plan each fixture runs, and the step sequence with the container faked.

APIGW_TASK = next(REPO.glob("tasks/*/apigw-redeploy-hcl-raw"))
STEP1, STEP2 = "01-initial-deploy", "02-change-request"


def _apigw_steps():
    import tomllib
    return pe.task_steps(tomllib.loads((APIGW_TASK / "task.toml").read_text()))


def test_task_steps_merge_the_task_verifier_env_under_the_steps():
    toml = {"verifier": {"env": {"A": "task", "B": "task"}},
            "steps": [{"name": "01-a", "min_reward": 1.0, "verifier": {"env": {"B": "step"}}}, {"name": "02-b"}]}
    assert pe.task_steps(toml) == [pe.TaskStep("01-a", 1.0, {"A": "task", "B": "step"}),
                                   pe.TaskStep("02-b", None, {"A": "task", "B": "task"})]
    assert pe.task_steps({}) == []


def test_every_fixture_reaches_the_final_step_through_its_own_or_the_reference_step():
    fixtures = pe.enumerate_fixtures(APIGW_TASK, None, _apigw_steps())
    step1_ref = pe.StepPlan(STEP1, f"steps/{STEP1}/solution/solve.sh", 1.0)
    ref = fixtures[0]
    assert ref.plan == (step1_ref, pe.StepPlan(STEP2, "solution/solve.sh", 1.0))
    broken = [f for f in fixtures if f.label.startswith("broken/")]
    assert {f.label for f in broken} == {f"broken/{p.name}" for p in (APIGW_TASK / "solution" / "broken").iterdir()}
    for f in broken:
        own = Path(f.rel_solve).parent / "steps" / STEP1 / "solve.sh"
        step1 = pe.StepPlan(STEP1, str(own), 1.0) if (APIGW_TASK / own).is_file() else step1_ref
        assert f.plan == (step1, pe.StepPlan(STEP2, f.rel_solve, 0.0)) and f.expect == 0.0


def test_the_missing_triggers_fixture_deploys_its_own_triggerless_step_one():
    # Replayed after the step reference, the fixture's dropped `triggers` would
    # force a replacement at step 02 and the stale stage would never happen.
    for task in (APIGW_TASK, next(REPO.glob("tasks/*/apigw-redeploy-hcl-modules"))):
        fx = next(f for f in pe.enumerate_fixtures(task, None, _apigw_steps())
                  if f.label == "broken/stale-deployment-no-triggers")
        own = f"solution/broken/stale-deployment-no-triggers/steps/{STEP1}/solve.sh"
        assert fx.plan[0] == pe.StepPlan(STEP1, own, 1.0)


def test_single_step_fixtures_carry_no_plan():
    assert all(not f.plan for f in pe.enumerate_fixtures(AWSCDK_TASK))


def _two_step_task(tmp_path, min_reward=1.0):
    task = tmp_path / "t"
    for rel in ("solution/solve.sh", "steps/01-a/solution/solve.sh", "steps/01-a/solution/broken/bad/solve.sh"):
        (task / rel).parent.mkdir(parents=True, exist_ok=True)
        (task / rel).write_text("#!/usr/bin/env bash\n")
    return task, [pe.TaskStep("01-a", min_reward, {}), pe.TaskStep("02-b", None, {})]


def test_a_step_local_broken_fixture_is_scored_at_its_own_step(tmp_path):
    task, steps = _two_step_task(tmp_path)
    bad = pe.enumerate_fixtures(task, None, steps)[-1]
    assert bad.label == "steps/01-a/broken/bad" and bad.expect == 0.0
    assert bad.plan == (pe.StepPlan("01-a", "steps/01-a/solution/broken/bad/solve.sh", 0.0),)


def test_a_step_local_broken_fixture_on_an_ungated_step_is_refused(tmp_path):
    task, steps = _two_step_task(tmp_path, min_reward=0.0)
    with pytest.raises(pe.PreflightError, match="min_reward"):
        pe.enumerate_fixtures(task, None, steps)


def test_a_missing_step_reference_is_refused(tmp_path):
    task, steps = _two_step_task(tmp_path)
    (task / "steps/01-a/solution/solve.sh").unlink()
    with pytest.raises(pe.PreflightError, match="steps/01-a/solution/solve.sh"):
        pe.enumerate_fixtures(task, None, steps)


def _write(task, rel):
    (task / rel).parent.mkdir(parents=True, exist_ok=True)
    (task / rel).write_text("#!/usr/bin/env bash\n")


def _three_step_task(tmp_path):
    task = tmp_path / "t"
    for rel in ("solution/solve.sh", "steps/01-a/solution/solve.sh", "steps/02-b/solution/solve.sh"):
        _write(task, rel)
    return task, [pe.TaskStep("01-a", 1.0, {}), pe.TaskStep("02-b", 1.0, {}), pe.TaskStep("03-c", None, {})]


def test_a_fixture_step_form_replaces_only_its_own_step(tmp_path):
    task, steps = _three_step_task(tmp_path)
    _write(task, "solution/broken/bad/solve.sh")
    _write(task, "solution/broken/bad/steps/01-a/solve.sh")
    _write(task, "solution/broken/other/solve.sh")
    fixtures = {f.label: f for f in pe.enumerate_fixtures(task, None, steps)}
    assert fixtures["broken/bad"].plan == (
        pe.StepPlan("01-a", "solution/broken/bad/steps/01-a/solve.sh", 1.0),
        pe.StepPlan("02-b", "steps/02-b/solution/solve.sh", 1.0),
        pe.StepPlan("03-c", "solution/broken/bad/solve.sh", 0.0),
    )
    assert fixtures["broken/other"].plan[0] == pe.StepPlan("01-a", "steps/01-a/solution/solve.sh", 1.0)
    assert fixtures["reference"].plan[0] == pe.StepPlan("01-a", "steps/01-a/solution/solve.sh", 1.0)


def test_an_alt_solution_may_carry_a_step_form_too(tmp_path):
    task, steps = _three_step_task(tmp_path)
    _write(task, "solution/alt/solve.sh")
    _write(task, "solution/alt/steps/02-b/solve.sh")
    alt = next(f for f in pe.enumerate_fixtures(task, None, steps) if f.label == "alt/alt")
    assert [p.rel_solve for p in alt.plan] == [
        "steps/01-a/solution/solve.sh", "solution/alt/steps/02-b/solve.sh", "solution/alt/solve.sh"]


def test_a_step_local_fixture_may_carry_an_earlier_step_form(tmp_path):
    task, steps = _three_step_task(tmp_path)
    _write(task, "steps/02-b/solution/broken/bad/solve.sh")
    _write(task, "steps/02-b/solution/broken/bad/steps/01-a/solve.sh")
    bad = next(f for f in pe.enumerate_fixtures(task, None, steps) if f.label == "steps/02-b/broken/bad")
    assert bad.plan == (pe.StepPlan("01-a", "steps/02-b/solution/broken/bad/steps/01-a/solve.sh", 1.0),
                        pe.StepPlan("02-b", "steps/02-b/solution/broken/bad/solve.sh", 0.0))


@pytest.mark.parametrize("step", ["03-c", "99-nope"])
def test_a_step_form_naming_no_earlier_step_is_refused(tmp_path, step):
    task, steps = _three_step_task(tmp_path)
    _write(task, "solution/broken/bad/solve.sh")
    _write(task, f"solution/broken/bad/steps/{step}/solve.sh")
    with pytest.raises(pe.PreflightError, match=step):
        pe.enumerate_fixtures(task, None, steps)


def test_a_step_form_directory_without_its_solve_is_refused(tmp_path):
    task, steps = _three_step_task(tmp_path)
    _write(task, "solution/broken/bad/solve.sh")
    (task / "solution/broken/bad/steps/01-a").mkdir(parents=True)
    with pytest.raises(pe.PreflightError, match="solution/broken/bad/steps/01-a/solve.sh"):
        pe.enumerate_fixtures(task, None, steps)


def test_only_the_final_reward_strategy_is_mirrored(tmp_path):
    with pytest.raises(pe.PreflightError, match="mean"):
        pe.check_steps(tmp_path, {"multi_step_reward_strategy": "mean"}, [pe.TaskStep("01-a", 1.0, {})])


class FakeBox:
    """The Sandbox surface run_steps uses. `rewards[(step, phase)]` is what
    /logs/verifier/reward.txt holds after that step's solve or verifier."""

    def __init__(self, rewards, log_dir):
        self.rewards, self.log_dir, self.calls, self.reward = rewards, log_dir, [], ""

    def exec(self, script, *, role=None, env=None, log):
        step = self.log_dir.name
        self.calls.append((step, log, role, dict(env or {}), script))
        if "bash /tests/test.sh" in script:
            self.reward = self.rewards.get((step, "verify"), "")
        elif log == "solve.log":
            self.reward = self.rewards.get((step, "solve"), "")
        elif "rm -rf /tests /logs/verifier" in script or "/logs/verifier &&" in script:
            self.reward = ""
        return 0

    def read(self, path):
        return self.reward if path == "/logs/verifier/reward.txt" else ""

    def copy_out(self, src, dest):
        pass

    def route_execute_api(self):
        self.calls.append((self.log_dir.name, "route", None, {}, ""))
        return []


def _run(tmp_path, rewards, task_dir=APIGW_TASK, steps=None, fixture=None):
    steps = steps or _apigw_steps()
    fixture = fixture or pe.enumerate_fixtures(task_dir, None, steps)[0]
    tmp_path.mkdir(parents=True, exist_ok=True)
    box, res = FakeBox(rewards, tmp_path), pe.FixtureResult(fixture)
    roles = {"pre_invoke": "Pre", "agent": "Agent", "verifier": "Verifier"}
    ctx = {"steps": steps, "deploy": "deploy-cmd"}
    pe.run_steps(box, task_dir, fixture, res, ctx, roles, tmp_path)
    return box, res


def test_each_step_runs_solve_deploy_then_its_own_verifier(tmp_path):
    rewards = {(STEP1, "solve"): "1.0", (STEP1, "verify"): "1.0", (STEP2, "solve"): "1.0", (STEP2, "verify"): "1.0"}
    box, res = _run(tmp_path, rewards)
    phases = [(s, log) for s, log, *_ in box.calls if log in ("solve.log", "deploy.log", "route", "verifier.log")]
    assert phases == [(s, p) for s in (STEP1, STEP2) for p in ("solve.log", "deploy.log", "route", "verifier.log")]
    solves = [c for c in box.calls if c[1] == "solve.log"]
    assert f"bash steps/{STEP1}/solution/solve.sh" in solves[0][4] and "bash solution/solve.sh" in solves[1][4]
    assert all("LIVE" not in c[3] and c[2] == "Agent" for c in solves)
    verifies = [c for c in box.calls if c[1] == "verifier.log"]
    assert all(c[2] == "Verifier" and c[3]["SPEC_LIVE_CHECK_GATING"] == "true" for c in verifies)
    uploads = [c[4] for c in box.calls if "rm -rf /tests /logs/verifier" in c[4]]
    assert [f"steps/{s}/tests/." in u for s, u in zip((STEP1, STEP2), uploads)] == [True, True]
    assert [s.reward for s in res.steps] == ["1.0", "1.0"] and res.reward == "1.0" and res.ok


def test_a_failed_gated_step_stops_the_sequence_and_is_scored(tmp_path):
    box, res = _run(tmp_path, {(STEP1, "verify"): "0.0"})
    assert [s.step for s in res.steps] == [STEP1] and res.reward == "0.0"
    assert not any(c[0] == STEP2 for c in box.calls)
    assert "min_reward" in res.note and not res.ok


def test_a_broken_fixture_must_pass_the_earlier_steps(tmp_path):
    steps = _apigw_steps()
    broken = next(f for f in pe.enumerate_fixtures(APIGW_TASK, None, steps) if f.expect == 0.0)
    _, green_then_red = _run(tmp_path / "a", {(STEP1, "verify"): "1.0", (STEP2, "verify"): "0.0"}, fixture=broken)
    assert green_then_red.ok
    _, red_early = _run(tmp_path / "b", {(STEP1, "verify"): "0.0"}, fixture=broken)
    assert red_early.reward == "0.0" and not red_early.ok


def test_a_step_pre_invoke_runs_first_and_its_failure_aborts_the_step(tmp_path):
    task, _ = _two_step_task(tmp_path / "task")
    (task / "steps/02-b/pre_invoke").mkdir(parents=True)
    (task / "steps/02-b/pre_invoke/pre_invoke.sh").write_text("#!/usr/bin/env bash\n")
    steps = [pe.TaskStep("01-a", 1.0, {}), pe.TaskStep("02-b", None, {})]
    ref = pe.enumerate_fixtures(task, None, steps)[0]
    box, res = _run(tmp_path / "out", {("01-a", "verify"): "1.0", ("02-b", "verify"): "1.0"},
                    task_dir=task, steps=steps, fixture=ref)
    step2 = [c for c in box.calls if c[0] == "02-b" and c[1]]
    assert step2[0][1] == "pre_invoke.log" and step2[0][2] == "Pre" and "cd /pre_invoke" in step2[0][4]
    assert res.ok

    class FailingPreInvoke(FakeBox):
        def exec(self, script, *, role=None, env=None, log):
            super().exec(script, role=role, env=env, log=log)
            return 1 if log == "pre_invoke.log" else 0

    (tmp_path / "out2").mkdir()
    box = FailingPreInvoke({("01-a", "verify"): "1.0"}, tmp_path / "out2")
    res = pe.FixtureResult(ref)
    pe.run_steps(box, task, ref, res, {"steps": steps, "deploy": "d"},
                 {"pre_invoke": "Pre", "agent": "Agent", "verifier": "Verifier"}, tmp_path / "out2")
    assert [s.step for s in res.steps] == ["01-a", "02-b"] and res.steps[-1].reward == "-"
    assert not any(c[0] == "02-b" and c[1] == "solve.log" for c in box.calls) and not res.ok


def test_a_multi_step_fixture_is_ok_only_when_every_planned_step_matched():
    fx = pe.Fixture("broken/x", "solution/broken/x/solve.sh", 0.0,
                    plan=(pe.StepPlan("01-a", "s1", 1.0), pe.StepPlan("02-b", "s2", 0.0)))
    assert pe.FixtureResult(fx, reward="0.0", steps=[pe.StepOutcome("01-a", reward="1.0"),
                                                     pe.StepOutcome("02-b", reward="0.0")]).ok
    assert not pe.FixtureResult(fx, reward="0.0", steps=[pe.StepOutcome("01-a", reward="0.0")]).ok
    assert not pe.FixtureResult(fx, reward="0.0", steps=[pe.StepOutcome("01-a", reward="VOID"),
                                                         pe.StepOutcome("02-b", reward="0.0")]).ok



def test_every_step_before_the_scored_one_must_leave_the_neighbours_standing():
    fx = pe.Fixture("reference", "solution/solve.sh", 1.0, expect_neighbours="pass",
                    plan=(pe.StepPlan("01-a", "s1", 1.0), pe.StepPlan("02-b", "solution/solve.sh", 1.0)))

    def result(first):
        return pe.FixtureResult(fx, reward="1.0", neighbours="pass", steps=[
            pe.StepOutcome("01-a", reward="1.0", neighbours=first),
            pe.StepOutcome("02-b", reward="1.0", neighbours="pass")])

    assert result("pass").ok
    assert not result("fail").ok and not result("-").ok


def test_neighbour_destroyed_deletes_after_the_final_steps_solve(tmp_path):
    task, _ = _two_step_task(tmp_path / "task")
    steps = [pe.TaskStep("01-a", 1.0, {}), pe.TaskStep("02-b", None, {})]
    fx = pe.Fixture(pe.NEIGHBOUR_DESTROYED, "solution/solve.sh", 1.0, expect_neighbours="fail",
                    plan=pe._plan(task, steps, 1, "solution/solve.sh", 1.0))
    box, _ = _run(tmp_path / "out", {("01-a", "verify"): "1.0", ("02-b", "verify"): "1.0"},
                  task_dir=task, steps=steps, fixture=fx)
    logs = [(c[0], c[1]) for c in box.calls if c[1] in ("solve.log", "destroy-one.log", "deploy.log")]
    assert logs == [("01-a", "solve.log"), ("01-a", "deploy.log"),
                    ("02-b", "solve.log"), ("02-b", "destroy-one.log"), ("02-b", "deploy.log")]

# Seeded files: the generator appends one COPY block to the task Dockerfile.

SEEDED_TASK = next(REPO.glob("tasks/*/apigw-openapi-hcl-raw"))


def _copy_env(task, tmp_path):
    fake = tmp_path / task.name
    src = task / "environment"
    for p in src.rglob("*"):
        if p.is_file() and not {"node_modules", ".terraform"} & set(p.parts):
            dest = fake / "environment" / p.relative_to(src)
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(p.read_bytes())
    return fake


def test_a_seeded_files_task_matches_its_arm_plus_the_generator_block():
    spec = pe.load_spec(pe.spec_path("apigw-openapi"))
    assert spec.seeded_files
    pe.check_environment_matches_arm(SEEDED_TASK, "hcl_raw", spec)
    with pytest.raises(pe.PreflightError, match="Dockerfile"):
        pe.check_environment_matches_arm(SEEDED_TASK, "hcl_raw")


@pytest.mark.parametrize("edit", [
    lambda t: t.replace("COPY workspace/docs/widgets-api.md ./docs/widgets-api.md\n", ""),
    lambda t: t.replace("WORKDIR /app/project\nCOPY workspace/", "WORKDIR /app/project\nRUN true\nCOPY workspace/"),
    lambda t: t + "RUN true\n",
])
def test_anything_beyond_the_seeded_files_block_is_refused(tmp_path, edit):
    spec = pe.load_spec(pe.spec_path("apigw-openapi"))
    fake = _copy_env(SEEDED_TASK, tmp_path)
    dockerfile = fake / "environment" / "Dockerfile"
    edited = edit(dockerfile.read_text())
    assert edited != dockerfile.read_text()
    dockerfile.write_text(edited)
    with pytest.raises(pe.PreflightError, match="seeded-files"):
        pe.check_environment_matches_arm(fake, "hcl_raw", spec)


def test_a_spec_without_seeded_files_still_needs_a_byte_identical_dockerfile(tmp_path):
    spec = pe.load_spec(pe.spec_path("lambda-alias-tracks-unpublished-latest"))
    pe.check_environment_matches_arm(AWSCDK_TASK, "awscdk", spec)
    fake = _copy_env(AWSCDK_TASK, tmp_path)
    dockerfile = fake / "environment" / "Dockerfile"
    dockerfile.write_text(dockerfile.read_text() + "RUN true\n")
    with pytest.raises(pe.PreflightError, match="Dockerfile"):
        pe.check_environment_matches_arm(fake, "awscdk", spec)


# Static-only tasks: the live trial plans from empty state, so nothing deploys.

STATIC_SPEC = "iam-managed-policy-exclusive-vs-attachment"
STATIC_TASK = next(REPO.glob(f"tasks/*/{STATIC_SPEC}-hcl-raw"))


def test_live_tiers_come_from_the_spec_model():
    spec = pe.load_spec(pe.spec_path(STATIC_SPEC))
    assert not pe.has_live_tier(spec)
    assert pe.has_live_tier(pe.load_spec(pe.spec_path("lambda-alias-tracks-unpublished-latest")))
    spec.verifier.neighbours.enabled = True
    assert pe.has_live_tier(spec)


class FakeSandbox(FakeBox):
    """Sandbox as run_fixture drives it on a seed-free single-step task."""

    made: list = []

    def __init__(self, name, arm, ca_dir, log_dir):
        super().__init__({}, log_dir)
        FakeSandbox.made.append(self)

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        pass

    def provision_roles(self, roles):
        pass

    def copy_in(self, src, dest):
        pass

    def exec(self, script, *, role=None, env=None, log):
        rc = super().exec(script, role=role, env=env, log=log)
        if log in ("solve.log", "verifier.log"):
            self.reward = "1.0"
        return rc


def _single_step(tmp_path, monkeypatch, deploy_before_verify):
    monkeypatch.setattr(pe, "Sandbox", FakeSandbox)
    FakeSandbox.made = []
    ctx = {"out": tmp_path, "run_id": "t", "seq": 0, "ca_dir": tmp_path, "toml": {}, "stage": tmp_path,
           "deploy": "deploy-cmd", "deploy_before_verify": deploy_before_verify}
    res = pe.run_fixture(STATIC_TASK, STATIC_SPEC, "hcl_raw", pe.enumerate_fixtures(STATIC_TASK)[0], ctx)
    return [c[1] for c in FakeSandbox.made[0].calls], res


def test_a_static_only_task_is_verified_without_a_deploy(tmp_path, monkeypatch):
    logs, res = _single_step(tmp_path, monkeypatch, False)
    assert "deploy.log" not in logs and "route" not in logs and "verifier.log" in logs
    assert res.deploy_rc == pe.NOT_RUN and res.reward == "1.0" and res.ok


def test_a_task_with_a_live_tier_deploys_before_its_verifier(tmp_path, monkeypatch):
    logs, res = _single_step(tmp_path, monkeypatch, True)
    assert logs.index("deploy.log") < logs.index("verifier.log") and res.deploy_rc == "0" and res.ok
