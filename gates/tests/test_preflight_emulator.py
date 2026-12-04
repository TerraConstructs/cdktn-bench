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
