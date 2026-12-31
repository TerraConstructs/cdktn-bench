"""The bridge arm's image and its vendored packages, read as files: no docker,
no npm, and green in a checkout that does not hold the git-ignored tarballs.

What it protects: the image differing from awscdk's in anything but the backend,
the four places a tarball digest is written disagreeing, and the provider mirror
missing a version the backend emits.
"""

from __future__ import annotations

import hashlib
import json
import re
import shutil
import subprocess
import sys
import tarfile
from pathlib import Path

import pytest

import gen
from spec_model import load_spec

REPO_ROOT = gen.REPO_ROOT
sys.path.insert(0, str(REPO_ROOT / "scripts"))
import bridge_tarballs  # noqa: E402

ARM = REPO_ROOT / "arms" / "bridge"
ENV = ARM / "environment"
AWSCDK = REPO_ROOT / "arms" / "awscdk" / "environment"
MANIFEST = json.loads((ARM / "tarballs.manifest.json").read_text())
LOCK = json.loads((ENV / "workspace/package-lock.json").read_text())["packages"]
AWSCDK_LOCK = json.loads((AWSCDK / "workspace/package-lock.json").read_text())["packages"]
PACKAGE = json.loads((ENV / "workspace/package.json").read_text())
SPEC = load_spec(REPO_ROOT / "specs" / "s3-bucket-hardening-decomposition.yaml")


def test_a_digest_is_the_same_wherever_it_is_written() -> None:
    listed = dict(reversed(line.split()) for line in (ENV / "vendor.sha256").read_text().splitlines())
    declared = {**PACKAGE.get("dependencies", {}), **PACKAGE.get("devDependencies", {})}
    assert set(listed) == {t["file"] for t in MANIFEST["tarballs"]}
    for entry in MANIFEST["tarballs"]:
        locked = LOCK["node_modules/" + entry["name"]]
        assert listed[entry["file"]] == entry["sha256"]
        assert locked["integrity"] == entry["integrity"], entry["name"]
        assert locked["version"] == entry["version"], entry["name"]
        assert locked["resolved"] == f"file:vendor/{entry['file']}"
        assert declared.get(entry["name"], locked["resolved"]) == locked["resolved"]


def test_every_other_package_is_the_awscdk_arms() -> None:
    vendored = {"node_modules/" + t["name"] for t in MANIFEST["tarballs"]}
    shared = (set(LOCK) & set(AWSCDK_LOCK)) - vendored - {""}
    assert shared, "the two lock files share nothing: the comparison is vacuous"
    drift = {
        name: (LOCK[name]["version"], AWSCDK_LOCK[name]["version"])
        for name in shared if LOCK[name]["version"] != AWSCDK_LOCK[name]["version"]
    }
    assert drift == {}


def test_the_mirror_holds_exactly_the_versions_the_backend_emits() -> None:
    text = (ENV / "mirror-src/main.tf").read_text()
    mirrored = dict(re.findall(r'source\s*=\s*"([^"]+)"\s*\n\s*version\s*=\s*"=?\s*([^"]+)"', text))
    emitted: dict[str, str] = {}
    for path in (REPO_ROOT / "generator/tests/fixtures/bridge").glob("*/*/cdk.tf.json"):
        for pin in json.loads(path.read_text())["terraform"]["required_providers"].values():
            emitted[pin["source"]] = pin["version"]
    assert mirrored == emitted
    assert mirrored["cdktn-io/awscc"] == MANIFEST["awscc_provider_version"]


def _pins(dockerfile: Path) -> dict[str, str]:
    text = dockerfile.read_text()
    pins = dict(re.findall(r"^ARG ([A-Z_]+)=(\S+)$", text, re.M))
    pins["FROM"] = re.search(r"^FROM (\S+)", text, re.M).group(1)
    pins["sha256"] = " ".join(sorted(re.findall(r'SHA256="([0-9a-f]{64})"', text)))
    return pins


def test_shared_pins_equal_the_awscdk_arms() -> None:
    ours, theirs = _pins(ENV / "Dockerfile"), _pins(AWSCDK / "Dockerfile")
    assert ours.pop("TERRAFORM_VERSION") == _pins(REPO_ROOT / "arms/terraconstructs/environment/Dockerfile")["TERRAFORM_VERSION"]
    assert ours == {k: v for k, v in theirs.items() if k in ours}
    assert set(theirs) - set(ours) <= {"AWS_CDK_VERSION", "CDK_CLI_VERSION"}


def test_the_patch_is_the_one_the_manifest_names() -> None:
    patched = [t for t in MANIFEST["tarballs"] if "patch" in t["source"]]
    assert patched
    for entry in patched:
        body = (REPO_ROOT / "arms/bridge" / entry["source"]["patch"]).read_bytes()
        assert hashlib.sha256(body).hexdigest() == entry["source"]["patch_sha256"]


def test_no_tarball_is_tracked() -> None:
    out = subprocess.run(["git", "ls-files", "*.tgz"], cwd=REPO_ROOT, capture_output=True, text=True, check=True)
    assert "bridge" not in out.stdout
    ignored = subprocess.run(
        ["git", "check-ignore", "arms/bridge/environment/workspace/vendor/x.tgz",
         "tasks/anchor/s3-bucket-hardening-decomposition-bridge/environment/workspace/vendor/x.tgz"],
        cwd=REPO_ROOT, capture_output=True, text=True,
    )
    assert len(ignored.stdout.split()) == 2


@pytest.mark.parametrize("staged", [False, True])
def test_generation_does_not_depend_on_staged_packages(tmp_path: Path, monkeypatch, staged: bool) -> None:
    """A clean checkout and one that ran `fetch` must emit the same task."""
    arms = tmp_path / "arms"
    shutil.copytree(ARM, arms / "bridge", ignore=shutil.ignore_patterns("*.tgz", "node_modules"))
    vendor = arms / "bridge/environment/workspace/vendor"
    if staged:
        (vendor / "aws-cdk-lib.tgz").write_bytes(b"x")
    monkeypatch.setattr(gen, "ARMS_DIR", arms)
    gen.write_environment(SPEC, "bridge", tmp_path / "out")
    committed = gen.task_dir(SPEC, "bridge") / "environment"
    assert (tmp_path / "out/Dockerfile").read_bytes() == (committed / "Dockerfile").read_bytes()
    assert not list((tmp_path / "out").rglob("*.tgz"))
    assert (tmp_path / "out/workspace/vendor/.gitkeep").is_file()


def test_a_missing_package_is_named_with_the_command_that_fixes_it(tmp_path: Path, capsys) -> None:
    assert bridge_tarballs.refuse(bridge_tarballs.problems(tmp_path)) == 1
    err = capsys.readouterr().err
    assert "aws-cdk-lib.tgz: missing" in err and "bridge_tarballs.py" in err


@pytest.fixture
def tasks(tmp_path: Path, monkeypatch) -> Path:
    """One awscdk and one bridge task the runner accepts, and an empty arm vendor/."""
    root = tmp_path / "tasks/anchor"
    for arm in ("awscdk", "bridge"):
        name = f"s3-bucket-hardening-decomposition-{arm}"
        shutil.copytree(REPO_ROOT / "tasks/anchor" / name, root / name, ignore=shutil.ignore_patterns("*.tgz"))
    (tmp_path / "vendor").mkdir()
    monkeypatch.setattr(bridge_tarballs, "VENDOR", tmp_path / "vendor")
    return root


@pytest.mark.parametrize("selection, wanted", [
    ([], 1),
    (["--include-task-name", "*bridge*"], 1),
    (["-i", "s3-bucket-hardening-decomposition-bridge"], 1),
    (["--include-task-name=*-awscdk"], 0),
    (["-x", "*-bridge"], 0),
    (["-l", "1"], 0),
])
def test_a_run_needs_the_packages_only_if_it_would_run_a_bridge_task(
    tasks: Path, capsys, selection: list[str], wanted: int
) -> None:
    """The arm holds one wrong file and lacks the rest: only a bridge run minds."""
    (bridge_tarballs.VENDOR / "cdktn.tgz").write_bytes(b"x")
    argv = ["run", "-a", "claude-code", "-m", "m", "-k", "1", "--path", str(tasks),
            "--scenario-path", str(REPO_ROOT / "scenarios"), "--ak", "max_turns=100", *selection]
    assert len(bridge_tarballs.run_vendor_dirs(argv)) == wanted
    assert bridge_tarballs.main(["stage", "--for-run", *argv]) == wanted
    assert ("aws-cdk-lib.tgz: missing" in capsys.readouterr().err) == bool(wanted)


def test_a_registry_run_is_resolved_from_the_registry() -> None:
    argv = ["run", "--registry-path", str(REPO_ROOT / "local-registry.json"), "-d", "cdktn-bench-anchor@0.1.0"]
    found = {d.parents[2].name for d in bridge_tarballs.run_vendor_dirs(argv)}
    assert found == {p.name for p in REPO_ROOT.glob("tasks/*/*-bridge")}


def test_staging_again_does_not_touch_a_file_that_is_already_right(tasks: Path, tmp_path: Path) -> None:
    """A second run must not take a file out of a build context being read."""
    vendor = tasks / "s3-bucket-hardening-decomposition-bridge/environment/workspace/vendor"
    src, dest = tmp_path / "vendor/a.tgz", vendor / "a.tgz"
    src.write_bytes(b"new")
    dest.write_bytes(b"new")
    copied = dest.stat().st_ino
    bridge_tarballs.place(src, dest)
    assert dest.stat().st_ino == copied, "an equal copy was replaced"
    dest.write_bytes(b"old")
    bridge_tarballs.place(src, dest)
    assert dest.samefile(src)
    bridge_tarballs.place(src, dest)
    assert dest.read_bytes() == b"new"
    assert not list(tasks.rglob("*.tmp"))


def test_the_provider_package_and_the_map_are_the_pinned_ones() -> None:
    tarball = ENV / "workspace/vendor/cdktn-awscc.tgz"
    if not tarball.is_file():
        pytest.skip("vendored packages not fetched: scripts/bridge_tarballs.py fetch --from DIR")
    assert bridge_tarballs.map_sha256(tarball) == MANIFEST["bridge_map_sha256"]
    with tarfile.open(tarball) as tar:
        index = json.loads(tar.extractfile("package/bridge-data/index.json").read())
    assert index["awsccProviderVersion"] == MANIFEST["awscc_provider_version"]
