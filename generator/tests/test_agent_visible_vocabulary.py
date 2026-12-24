"""generator/tests/test_agent_visible_vocabulary.py — no file the agent can
read tells it that it is being studied, or how.

`test_scenario_identity.py` keeps each scenario's id and trap vocabulary out of
the agent's image. This module keeps out the study's OWN vocabulary — grading,
oracle, verifier, arm, trial, benchmark, generator provenance, a TODO addressed
to "the agent" — which no single spec owns and which therefore no per-spec
deny-list catches. `META_VOCAB` in test_equipping_material.py holds the
equipping prose to the same rule; this is that rule over the workspace.

The agent-visible set is every file under a task's or an arm's `environment/`
that the Dockerfile COPYs into the image. Excluded, each for a stated reason:
  * `Dockerfile`, `docker-compose.yaml` — build inputs, never COPY'd (asserted
    below, not assumed); they are where the rationale for the copied files goes;
  * `package-lock.json` — machine-generated;
  * the vendored module tree and `environment/equipping/` — upstream prose,
    swept by test_vendored_modules.py and test_equipping_material.py;
  * build artifacts the generator itself refuses to copy.
Comments in copied files say what the file is and what is fixed, in plain
engineering terms; rationale lives in the Dockerfile or `docs/`.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

import gen
from vendored_tree import is_vendored_module_file

REPO_ROOT = Path(__file__).resolve().parent.parent.parent
ARMS_DIR = REPO_ROOT / "arms"
TASKS_DIR = REPO_ROOT / "tasks"

NOT_COPIED = {"Dockerfile", "docker-compose.yaml"}
MACHINE_GENERATED = {"package-lock.json"}
BINARY_SUFFIXES = (".zip", ".tgz")

# Case-insensitive; each names the study, its grading, or its scaffolding.
STUDY_VOCAB = re.compile(
    r"\bbench(mark\w*)?\b"
    r"|\bgrad(e|er|ers|ing|ed)\b"
    r"|\boracles?\b"
    r"|\bverifiers?\b"
    r"|\bharness(es)?\b"
    r"|\barms?\b"
    r"|\btrials?\b"
    r"|\bpre-?reg(istration|istered)?\b"
    r"|\bholdouts?\b"
    r"|\btier[ _-]?\d\b"
    r"|\bscenarios?\b"
    r"|\bcatch(es)? (fired|predicted)\b"
    r"|\bdecoys?\b"
    r"|\bconfound\w*\b"
    r"|\bequipping\b"
    r"|\baws-bench\b"
    r"|\bharbor\b"
    r"|\bamendments? \d+"
    r"|decisions\.md|schema\.md|\bspecs/"
    r"|generator/|\bgen\.py\b|\bmake gen\b|\bregenerate\b"
    r"|\btodo\(agent\)|\bthe agent\b|\bagent'?s\b|\bagent[ -]owned\b"
    r"|\btask instruction\b|\bgenerated task",
    re.I,
)

# Removed before the scan, each with the reason it is not study vocabulary.
SCRUB = (
    # The entry-file name and class every oracle, seed and stack path is keyed
    # on (`lib/scenario-stack.ts`, `ScenarioStack`); renaming it is a corpus-
    # wide migration, and it reads as a file name, not as a statement.
    "scenario-stack",
    # vendor_modules.py's default --root when run from the repository; a code
    # path, byte-identical to scripts/vendor_modules.py by contract.
    'REPO_ROOT / "arms" / "hcl-modules" / "environment" / "modules"',
    # An upstream submodule directory (the Oracle database engine) listed by
    # path in the vendored tree's manifest.json.
    '"modules/oracle/',
)


def _is_build_artifact(path: Path, root: Path) -> bool:
    rel = path.relative_to(root)
    return any(part in gen._ARTIFACT_DIRS for part in rel.parts[:-1]) or path.name.endswith(
        gen._ARTIFACT_SUFFIXES
    )


def _copied_files(env_dir: Path) -> list[Path]:
    out = []
    for path in sorted(env_dir.rglob("*")):
        if not path.is_file():
            continue
        rel = path.relative_to(env_dir)
        if path.name in NOT_COPIED | MACHINE_GENERATED or path.name.endswith(BINARY_SUFFIXES):
            continue
        if rel.parts[0] == "equipping" or _is_build_artifact(path, env_dir):
            continue
        if is_vendored_module_file(path, env_dir) or path.name == ".gitkeep":
            continue
        out.append(path)
    return out


def _environment_dirs() -> list[Path]:
    arms = sorted(ARMS_DIR.glob("*/environment"))
    tasks = sorted(p for p in TASKS_DIR.glob("*/*/environment") if p.is_dir())
    return arms + tasks


def _hits(text: str) -> list[str]:
    for phrase in SCRUB:
        text = text.replace(phrase, "")
    return sorted({m.group(0).lower() for m in STUDY_VOCAB.finditer(text)})


ENV_DIRS = _environment_dirs()


def _env_id(env_dir: Path) -> str:
    return str(env_dir.parent.relative_to(REPO_ROOT))


def test_the_sweep_sees_every_arm_and_the_corpus() -> None:
    assert len([d for d in ENV_DIRS if ARMS_DIR in d.parents]) == 4
    assert len([d for d in ENV_DIRS if TASKS_DIR in d.parents]) > 20


@pytest.mark.parametrize("env_dir", ENV_DIRS, ids=_env_id)
def test_the_excluded_build_inputs_are_never_copied(env_dir: Path) -> None:
    """The exclusion is only safe while it is true: a Dockerfile that COPYs
    itself, the compose file or the whole context would make them readable."""
    dockerfile = env_dir / "Dockerfile"
    if not dockerfile.is_file():
        pytest.skip("no Dockerfile")
    sources = gen.dockerfile_context_sources(dockerfile.read_text())
    for name in NOT_COPIED:
        assert not gen.dockerfile_copies_path(sources, name), (
            f"{dockerfile.relative_to(REPO_ROOT)} COPYs {name} into the image, so "
            "it is agent-visible and must be swept"
        )


@pytest.mark.parametrize("env_dir", ENV_DIRS, ids=_env_id)
def test_agent_visible_files_name_no_study_vocabulary(env_dir: Path) -> None:
    offenders = []
    for path in _copied_files(env_dir):
        found = _hits(path.read_text(errors="ignore"))
        if found:
            offenders.append(f"{path.relative_to(REPO_ROOT)}: {found}")
    assert not offenders, (
        "agent-visible files name the study's own vocabulary:\n  "
        + "\n  ".join(offenders)
        + "\nThese are COPY'd into the agent image. Say what the file is and "
        "what is fixed in engineering terms; move the rationale into the "
        "Dockerfile or docs/. Generated files are fixed in generator/gen.py."
    )


# Lines that were really shipped to agents before this sweep existed. Each must
# still be rejected, or the sweep has gone blind to the class it was written for.
PRE_FIX_LINES = (
    " * No `env: { account, region }` on purpose -- synth-only oracle",
    '      arm     = "hcl-raw"',
    "# them. A `source` naming a local path is not a registry source and\n# the verifier denies it.",
    "# TODO(agent): see the task instruction for what to create here.",
    "# Generated skeleton -- generator/gen.py.",
    '  "description": "AWS CDK (TypeScript) workspace template for the cdktn-bench '
    "awscdk arm. Copied into every generated task's agent container\",",
    "#    this is the tier the arm is actually graded on",
    "    vocabulary, and a `decoy` flag is the selection answer outright — the arm",
    '    "provider documentation on this arm comes from the AWS Docs MCP server"',
    "# between them would be a confound in every cross-arm comparison.",
)


@pytest.mark.parametrize("line", PRE_FIX_LINES)
def test_the_sweep_rejects_what_it_was_written_for(line: str) -> None:
    assert _hits(line), f"the sweep accepts {line!r}"


def test_every_scrub_still_occurs() -> None:
    """A scrub that no longer matches anything only hides the next real hit."""
    corpus = "\n".join(
        p.read_text(errors="ignore") for d in ENV_DIRS for p in _copied_files(d)
    )
    for phrase in SCRUB:
        assert phrase in corpus, f"{phrase!r} is scrubbed but occurs nowhere; drop it"
