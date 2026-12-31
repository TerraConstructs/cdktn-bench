"""generator/tests/test_dockerfile_workspace_coverage.py — the guard for
docs/design/poisoned-workspace-design.md §9-B1 ("the `seeded_files` container
gap").

THE BUG THIS TEST WOULD HAVE CAUGHT: a generated task's Dockerfile used to be a
verbatim copy of its arm's Dockerfile, which COPYs only the NAMED arm-level
workspace paths it knows about (`COPY workspace/provider.tf ./provider.tf`, ...).
The generator, meanwhile, writes extra files into the task's workspace dir —
spec `seeded_files` (specs/SCHEMA.md §2.5), e.g. apigw-openapi's
`docs/widgets-api.md` and `lambda/placeholder.zip`. Those files therefore
existed on the HOST (in the build context, and in the sandbox tree
gates/oracle_falsifiability.py copies directly — which is exactly what masked
the bug) but were never inside the agent's container, while the generated
instruction.md told the agent to read them.

The invariant, stated once and enforced over every environment/ in the repo:

    every TASK-CONTENT file under an environment's workspace dir must be
    carried into the image by that environment's own Dockerfile.

"task content" is normally read off `git ls-files`, because `.gitignore`
already excludes the tsc/synth emit (`**/environment/workspace/lib/*.js`,
`cdktf.out/`, `node_modules/`, ...) — precisely the set that must NOT be baked
into an image — so git's own answer keeps this test from re-deriving (and
drifting from) that list.

**Fallback for an uncommitted task dir** (added 2026-08-20 alongside the first
brownfield scenario): a freshly generated, not-yet-committed task has zero
git-tracked files, and the old `assert tracked` turned that into a FAILURE —
which is backwards. The invariant matters most while a scenario is being
authored: an uncovered COPY written today is exactly what this test exists to
catch, and skipping it until after the commit is how such a COPY would ship.
When git reports nothing, the check falls back to walking the tree through
gen.py's OWN `_ARTIFACT_DIRS`/`_ARTIFACT_SUFFIXES`/`_JS_ALLOWLIST` filter — the
same one `workspace_files_missing_from_dockerfile` uses to decide which COPYs to
append — so the two can never disagree about what counts as task content.

Covers the ARM environments too, not just generated tasks: an arm-level
workspace file added without its COPY is the same bug one level up, and the
generator would faithfully propagate it into every task.
"""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest
from gen import (
    _ARTIFACT_DIRS,
    _ARTIFACT_SUFFIXES,
    _JS_ALLOWLIST,
    ARM_DIRNAME,
    ARM_WORKSPACE_SUBDIR,
    ARMS_DIR,
    REPO_ROOT,
    dockerfile_context_sources,
    dockerfile_copies_path,
    dockerfile_workspace_workdir,
    patch_dockerfile_workspace_copies,
    task_dir,
)
from spec_model import load_spec

# Every workspace-subdir name any arm uses (gen.ARM_WORKSPACE_SUBDIR: "workspace"
# for awscdk/hcl_raw, "app" for terraconstructs). Discovered from an
# environment/ dir rather than from the arm name so this also covers
# tasks/anchor/smoke, which is hand-maintained (ci/check-smoke-drift.sh) and has
# no arm mapping of its own.
_WORKSPACE_SUBDIRS = sorted(set(ARM_WORKSPACE_SUBDIR.values()))

# Files that are legitimately present in a workspace dir on the HOST but must
# NOT be COPY'd into the image. Keyed by "<env-dir-relative-to-repo-root>:
# <workspace-relative path>"; every entry needs a comment saying why the agent
# must not see it (a reference solution, a grading fixture, ...). EMPTY on
# purpose: as of this test's introduction nothing in any workspace is host-only
# — a workspace dir *is* the agent's /app/project, so "present but not COPY'd"
# is the bug, not a category. Anything added here without a justification is a
# regression in disguise.
HOST_ONLY_ALLOWLIST: dict[str, str] = {}


def _git_tracked(paths: list[str]) -> list[str]:
    try:
        out = subprocess.run(
            ["git", "ls-files", "-z", "--", *paths],
            cwd=REPO_ROOT,
            capture_output=True,
            text=True,
            check=True,
        )
    except (OSError, subprocess.CalledProcessError) as exc:  # pragma: no cover
        pytest.skip(f"git unavailable / not a work tree: {exc}")
    return [p for p in out.stdout.split("\0") if p]


def _workspace_content_files(env_dir: Path, workspace_subdir: str) -> list[str]:
    """Workspace-relative paths of every file under `env_dir/<workspace_subdir>`
    that gen.py itself considers TASK CONTENT (i.e. everything its own
    build-artifact filter does not exclude). Used only as the fallback for an
    uncommitted, freshly-generated task dir — see the caller."""
    workspace = env_dir / workspace_subdir
    found: list[str] = []
    for path in sorted(workspace.rglob("*")):
        if not path.is_file():
            continue
        rel = path.relative_to(workspace).as_posix()
        parts = rel.split("/")
        if any(p in _ARTIFACT_DIRS for p in parts[:-1]):
            continue
        if parts[-1].endswith(_ARTIFACT_SUFFIXES) and parts[-1] not in _JS_ALLOWLIST:
            continue
        found.append(rel)
    return found


def _environment_dirs() -> list[Path]:
    """Every environment/ in the repo that has a workspace dir: the three arms
    plus every generated task under tasks/ plus the hand-maintained smoke
    task."""
    roots = [ARMS_DIR, REPO_ROOT / "tasks"]
    found: list[Path] = []
    for root in roots:
        for dockerfile in sorted(root.rglob("environment/Dockerfile")):
            env_dir = dockerfile.parent
            if any((env_dir / sub).is_dir() for sub in _WORKSPACE_SUBDIRS):
                found.append(env_dir)
    assert found, "no environment/ dirs with a workspace found — bad discovery glob"
    return found


def _cases() -> list[tuple[str, Path, str]]:
    cases: list[tuple[str, Path, str]] = []
    for env_dir in _environment_dirs():
        for sub in _WORKSPACE_SUBDIRS:
            if (env_dir / sub).is_dir():
                rel = env_dir.relative_to(REPO_ROOT).as_posix()
                cases.append((f"{rel}[{sub}]", env_dir, sub))
    return cases


_CASES = _cases()


@pytest.mark.parametrize(
    ("env_dir", "workspace_subdir"),
    [(c[1], c[2]) for c in _CASES],
    ids=[c[0] for c in _CASES],
)
def test_every_tracked_workspace_file_is_copied_into_the_image(
    env_dir: Path, workspace_subdir: str
) -> None:
    """§9-B1: a file the agent is told about must actually reach the container."""
    workspace = env_dir / workspace_subdir
    env_rel = env_dir.relative_to(REPO_ROOT).as_posix()
    sources = dockerfile_context_sources((env_dir / "Dockerfile").read_text())

    ws_repo_rel = workspace.relative_to(REPO_ROOT).as_posix()
    # A path the index still carries but the working tree no longer has (a
    # generator run that DELETED a workspace file, before that deletion is
    # committed) reaches the container as nothing at all -- the invariant is
    # about files that EXIST, so the index is filtered by the working tree.
    tracked = [p for p in _git_tracked([ws_repo_rel]) if (REPO_ROOT / p).is_file()]
    if not tracked:
        # A task dir that was JUST generated and not yet committed (the normal
        # state while a new scenario is being authored) has zero git-tracked
        # files, and the invariant matters MORE there, not less — an uncovered
        # COPY authored today is exactly what this test exists to catch, and
        # deferring the check until after the commit is how it would ship.
        # Falls back to gen.py's OWN build-artifact filter
        # (workspace_files_missing_from_dockerfile walks the same tree with the
        # same _ARTIFACT_SUFFIXES/_ARTIFACT_DIRS/_JS_ALLOWLIST rules the
        # generator uses when deciding which COPYs to append), so the two can
        # never disagree about what counts as task content vs. emitted build
        # output — which is the only reason `git ls-files` was used as the
        # filter in the first place.
        on_disk = [
            f"{ws_repo_rel}/{rel}"
            for rel in _workspace_content_files(env_dir, workspace_subdir)
        ]
        assert on_disk, (
            f"{workspace} contains no task content at all — neither git-tracked "
            f"nor on disk. Did generation fail?"
        )
        tracked = on_disk

    missing = []
    for repo_rel in tracked:
        ws_rel = Path(repo_rel).relative_to(workspace.relative_to(REPO_ROOT)).as_posix()
        if f"{env_rel}:{ws_rel}" in HOST_ONLY_ALLOWLIST:
            continue
        if not dockerfile_copies_path(sources, f"{workspace_subdir}/{ws_rel}"):
            missing.append(ws_rel)

    assert not missing, (
        f"{env_rel}/Dockerfile never COPYs {len(missing)} file(s) that exist in "
        f"{env_rel}/{workspace_subdir}/ — they are visible on the host (and to the "
        f"host-side gates) but NOT to the agent in the container: {missing}. "
        f"Fix the generator (generator/gen.py::patch_dockerfile_workspace_copies) "
        f"or the arm Dockerfile — see docs/design/poisoned-workspace-design.md §9-B1."
    )


def test_guard_fails_when_a_copy_is_dropped(tmp_path: Path) -> None:
    """Negative control: the check above must actually FAIL on the pre-fix
    shape. Copies a real generated environment, deletes the generator-appended
    COPY block from its Dockerfile (reproducing the bug exactly), and asserts
    the coverage check reports the seeded files as missing."""
    # Resolved through the generator: a mutating task's shard depends on shard_count.
    spec = load_spec(REPO_ROOT / "specs" / "apigw-openapi.yaml")
    src = task_dir(spec, "hcl_raw") / "environment"
    env_dir = tmp_path / "environment"
    shutil.copytree(src, env_dir)

    arm_dockerfile = (ARMS_DIR / "hcl-raw" / "environment" / "Dockerfile").read_text()
    (env_dir / "Dockerfile").write_text(arm_dockerfile)  # the pre-fix verbatim copy

    sources = dockerfile_context_sources(arm_dockerfile)
    uncovered = [
        p.relative_to(env_dir / "workspace").as_posix()
        for p in sorted((env_dir / "workspace").rglob("*"))
        if p.is_file()
        and not dockerfile_copies_path(
            sources, f"workspace/{p.relative_to(env_dir / 'workspace').as_posix()}"
        )
    ]
    assert uncovered == ["docs/widgets-api.md", "lambda/placeholder.zip"]


def test_copy_parser_handles_the_shapes_the_arm_dockerfiles_use() -> None:
    text = (
        "FROM scratch\n"
        "# a comment\n"
        "COPY workspace/package.json workspace/package-lock.json ./\n"
        "COPY --chown=1000:1000 workspace/bin ./bin\n"
        'COPY ["workspace/cdk.json", "./cdk.json"]\n'
        "COPY workspace/a \\\n"
        "     workspace/b ./\n"
        "COPY --from=builder /opt/thing /opt/thing\n"
    )
    sources = dockerfile_context_sources(text)
    assert sources == [
        "workspace/package.json",
        "workspace/package-lock.json",
        "workspace/bin",
        "workspace/cdk.json",
        "workspace/a",
        "workspace/b",
    ]
    # directory COPY covers everything beneath it
    assert dockerfile_copies_path(sources, "workspace/bin/app.ts")
    assert dockerfile_copies_path(sources, "workspace/package.json")
    # --from=<stage> is not a build-context path and must not count as coverage
    assert not dockerfile_copies_path(sources, "opt/thing")
    assert not dockerfile_copies_path(sources, "workspace/openapi/widgets-api.json")


def test_workspace_workdir_is_derived_not_guessed() -> None:
    """The appended block must target the directory the arm's OWN workspace
    COPYs land in — /app/project for all four arms (DECISIONS.md
    "Agent-container baseline contract"). hcl-modules is included even though
    `gen.ARMS_PENDING_IMAGE` still refuses to emit its tasks: its image landed in
    phase 4, so its Dockerfile is readable and the derivation must hold for it
    before a phase-5 task relies on it."""
    for arm, sub in ARM_WORKSPACE_SUBDIR.items():
        dockerfile = ARMS_DIR / ARM_DIRNAME[arm] / "environment" / "Dockerfile"
        assert dockerfile_workspace_workdir(dockerfile.read_text(), sub) == "/app/project"


def test_patch_is_a_noop_without_seeded_files() -> None:
    """A task with nothing extra in its workspace keeps a Dockerfile
    byte-identical to its arm's."""
    text = (ARMS_DIR / "hcl-raw" / "environment" / "Dockerfile").read_text()
    assert patch_dockerfile_workspace_copies(text, "workspace", []) == text


def test_patch_emits_one_named_copy_per_file_preserving_relative_paths() -> None:
    text = (ARMS_DIR / "hcl-raw" / "environment" / "Dockerfile").read_text()
    patched = patch_dockerfile_workspace_copies(
        text, "workspace", ["lambda/placeholder.zip", "openapi/widgets-api.json"]
    )
    assert "COPY workspace/lambda/placeholder.zip ./lambda/placeholder.zip" in patched
    assert "COPY workspace/openapi/widgets-api.json ./openapi/widgets-api.json" in patched
    # never a blanket copy (arms/*/README.md "workspace split" — the named-COPY
    # discipline is deliberate). Checked against the parsed COPY *sources*, not
    # the raw text, so the block's own explanatory comment doesn't false-positive.
    sources = dockerfile_context_sources(patched)
    assert not any(s.rstrip("/") == "workspace" for s in sources)
    # ...and the patched Dockerfile now covers them
    assert dockerfile_copies_path(sources, "workspace/openapi/widgets-api.json")
    assert dockerfile_copies_path(sources, "workspace/lambda/placeholder.zip")
    # still ends on its CMD
    assert patched.rstrip().endswith('CMD ["/bin/bash"]')


def test_generated_awscdk_tasks_do_not_ship_the_arm_example_stack():
    """`lib/example-stack.ts` is the ARM image's offline-synth smoke test and
    must never reach a generated task's agent-visible workspace.

    Nothing in a generated task references it (bin/app.ts instantiates
    ScenarioStack; the patched preflight asserts on
    ScenarioStack.template.json), but it is READABLE by the agent and ships a
    fully hardened `s3.Bucket` -- a partial answer key for any S3 scenario,
    arm-asymmetric (no hcl_raw/terraconstructs equivalent, so it confounds
    cross-arm tokens-to-green), and the only agent-visible file that trips the
    identity deny-list.
    """
    # tasks/anchor/smoke is hand-maintained, not generated: its own bin/app.ts
    # imports ExampleStack (it IS the arm smoke test), so it keeps the file.
    offenders = sorted(
        str(p.relative_to(REPO_ROOT))
        for p in (REPO_ROOT / "tasks").rglob("*/environment/workspace/lib/example-stack.ts")
        if p.parts[-5] != "smoke"
    )
    assert offenders == [], (
        "generated awscdk task(s) still ship the arm's example-stack.ts "
        f"(answer-key leak + arm asymmetry): {offenders}"
    )
