"""Was a deployment archive built by a command rather than declared in code?

A non-gating row flag (`imperative_archive`, metrics/result_schema.json). It
never moves reward or validity: a solution that zips its Lambda package by hand
and one that declares it (`archive_file`, a CDK asset, the lambda module's
`source_path`) can both be correct, and the flag only records which one the
agent chose. No arm image ships the `zip` CLI (DECISIONS.md Amendment 60), so an
attempt to run it is recorded too, apart from the commands that built one.

Two sources, both read from what the trial keeps: the agent's Bash commands
(gates/audit.py's trajectory reader, the `(local-exec): Executing:` lines
Terraform prints included) and the graded plan or template under `artifacts/`.
`imperative` is null when neither source can decide: no trajectory, or a
`local-exec` whose command the plan does not spell out. Contract and examples:
docs/gates.md#imperative-archive.
"""

from __future__ import annotations

import json
import re
import shlex
from collections.abc import Iterable, Iterator
from pathlib import Path
from typing import Any

from gates.audit import (
    _classify_evidence_status,
    _observation_text,
    _segments,
    _steps_from_source,
    _tool_argv,
    iter_bash_calls,
    resolve_audit_sources,
    resolve_step_names,
)

ARTIFACTS_DIRNAME = "artifacts"
PLAN_NAME = "plan.json"
TEMPLATE_SUFFIX = ".template.json"
COMMAND_MAX = 200

# A command that ran, or may have: `unknown` is a call with no observation.
RAN_STATUSES = ("ok", "unknown")

_PYTHON_RE = re.compile(r"^python(?:\d+(?:\.\d+)?)?$")
_PY_ARCHIVE_CODE_RE = re.compile(r"ZipFile\s*\(|make_archive\s*\(")
_NODE_ARCHIVE_CODE_RE = re.compile(r"archiver|adm-zip|AdmZip|jszip|JSZip")
_SHELL_C = {"bash", "sh", "zsh", "dash", "ksh"}
# `python3 - <<EOF ... EOF`: the heredoc body is the program, and the segment
# scanner drops heredoc bodies as data, so this one shape is matched on the raw
# command text.
_PY_STDIN_HEREDOC_RE = re.compile(r"\bpython(?:\d+(?:\.\d+)?)?\s+-\s*<<")
_LOCAL_EXEC_RE = re.compile(r"\(local-exec\): Executing: \[(.*)\]")
_LOCAL_EXEC_FAILED = "local-exec provisioner error"


def _archive_kind(argv: list[str], depth: int = 0) -> str | None:
    """The archive-building tool one tokenized command runs, or None."""
    if not argv:
        return None
    tool = argv[0].rsplit("/", 1)[-1]
    args = argv[1:]
    if tool == "zip":
        return "zip"
    if _PYTHON_RE.match(tool):
        if "-m" in args and args[args.index("-m") + 1 : args.index("-m") + 2] == ["zipfile"]:
            return "python -m zipfile" if "-c" in args else None
        if "-c" in args and _PY_ARCHIVE_CODE_RE.search(" ".join(args)):
            return "python zipfile"
        return None
    if tool in ("7z", "7za") and args[:1] == ["a"]:
        return "7z"
    if tool == "node" and ("-e" in args or "--eval" in args) and _NODE_ARCHIVE_CODE_RE.search(" ".join(args)):
        return "node archive library"
    if tool in _SHELL_C and "-c" in args and depth < 3:
        inner = args[args.index("-c") + 1 : args.index("-c") + 2]
        if inner:
            return command_archive_kind(inner[0], depth + 1)
    return None


def command_archive_kind(command: str, depth: int = 0) -> str | None:
    """The first archive-building tool a shell command string runs, or None."""
    for seg in _segments(command):
        kind = _archive_kind(_tool_argv(seg), depth)
        if kind:
            return kind
    if _PY_STDIN_HEREDOC_RE.search(command) and _PY_ARCHIVE_CODE_RE.search(command):
        return "python zipfile"
    return None


def _local_exec_argvs(text: str) -> Iterator[list[str]]:
    """The argv Terraform prints for each `local-exec` it runs:
    `Executing: ["/bin/sh" "-c" "cd src && zip -r ../fn.zip ."]`."""
    for match in _LOCAL_EXEC_RE.finditer(text):
        try:
            argv = shlex.split(match.group(1))
        except ValueError:
            continue
        if argv:
            yield argv


def _entry(source: str, kind: str, command: str, **extra: Any) -> dict[str, Any]:
    entry = {"source": source, "kind": kind, "command": " ".join(command.split())[:COMMAND_MAX]}
    entry.update({k: v for k, v in extra.items() if v is not None})
    return entry


def scan_trajectory(trial_dir: Path) -> list[dict[str, Any]] | None:
    """Every archive-building command the agent ran, or None with no trajectory."""
    try:
        sources = resolve_audit_sources(trial_dir)
    except FileNotFoundError:
        return None
    merged = len(sources) > 1
    found: list[dict[str, Any]] = []
    for path, kind in sources:
        try:
            steps = _steps_from_source(path, kind)
        except (OSError, ValueError):
            return None
        step_name = path.parent.parent.name if merged else None
        for call in iter_bash_calls({"steps": steps}):
            archive = command_archive_kind(call["command"])
            if archive:
                tool = "python3" if archive.startswith("python") else archive.split()[0]
                status = _classify_evidence_status(
                    call["observation"], tool, call["structured_exit_code"]
                )
                found.append(_entry("trajectory", archive, call["command"], status=status, step_name=step_name))
            text = _observation_text(call["observation"])
            exec_status = "failed" if _LOCAL_EXEC_FAILED in text else "ok"
            for argv in _local_exec_argvs(text):
                archive = _archive_kind(argv)
                if archive:
                    found.append(
                        _entry("local-exec", archive, shlex.join(argv), status=exec_status, step_name=step_name)
                    )
    return found


def _walk_tf_modules(module: dict[str, Any]) -> Iterator[dict[str, Any]]:
    yield module
    for call in (module.get("module_calls") or {}).values():
        if isinstance(call, dict) and isinstance(call.get("module"), dict):
            yield from _walk_tf_modules(call["module"])


def _constant_strings(expr: Any) -> Iterable[str]:
    if isinstance(expr, dict) and "constant_value" in expr:
        value = expr["constant_value"]
        if isinstance(value, str):
            yield value
        elif isinstance(value, list):
            yield " ".join(str(v) for v in value)


def scan_plan(plan: dict[str, Any]) -> dict[str, Any]:
    """`{imperative, unreadable, declared}` read off a `terraform show -json` plan."""
    imperative: list[dict[str, Any]] = []
    unreadable: list[str] = []
    declared: set[str] = set()
    root = (plan.get("configuration") or {}).get("root_module") or {}
    for module in _walk_tf_modules(root):
        for res in module.get("resources") or []:
            if res.get("type") == "archive_file":
                declared.add("archive_file")
            if res.get("mode") == "data" and res.get("type") == "external":
                program = " ".join(_constant_strings((res.get("expressions") or {}).get("program")))
                kind = command_archive_kind(program) if program else None
                if kind:
                    imperative.append(_entry("plan", kind, program, address=res.get("address")))
            for prov in res.get("provisioners") or []:
                if prov.get("type") != "local-exec":
                    continue
                commands = list(_constant_strings((prov.get("expressions") or {}).get("command")))
                if not commands:
                    unreadable.append(str(res.get("address")))
                for command in commands:
                    kind = command_archive_kind(command)
                    if kind:
                        imperative.append(_entry("plan", kind, command, address=res.get("address")))
        for call in (module.get("module_calls") or {}).values():
            if isinstance(call, dict) and "source_path" in (call.get("expressions") or {}):
                declared.add("module source_path")
    return {"imperative": imperative, "unreadable": unreadable, "declared": sorted(declared)}


def scan_template(template: dict[str, Any]) -> dict[str, Any]:
    """A CloudFormation template only ever declares its packages: an asset."""
    declared = {
        "cdk asset"
        for res in (template.get("Resources") or {}).values()
        if isinstance(res, dict) and "aws:asset:path" in (res.get("Metadata") or {})
    }
    return {"imperative": [], "unreadable": [], "declared": sorted(declared)}


def _artifact_dirs(trial_dir: Path) -> list[Path]:
    steps = resolve_step_names(trial_dir)
    if steps:
        return [trial_dir / "steps" / name / ARTIFACTS_DIRNAME for name in reversed(steps)]
    return [trial_dir / ARTIFACTS_DIRNAME]


def scan_artifact(trial_dir: Path) -> dict[str, Any] | None:
    """The final step's graded plan or template, scanned; None if none was kept."""
    for artifacts in _artifact_dirs(trial_dir):
        plan = artifacts / PLAN_NAME
        templates = sorted(artifacts.glob("*" + TEMPLATE_SUFFIX)) if artifacts.is_dir() else []
        try:
            if plan.is_file():
                return scan_plan(json.loads(plan.read_text()))
            if len(templates) == 1:
                return scan_template(json.loads(templates[0].read_text()))
        except (OSError, ValueError):
            return None
    return None


def read_imperative_archive(trial_dir: str | Path) -> dict[str, Any]:
    """The row's `imperative_archive` object (metrics/result_schema.json).

    `imperative` is True when the plan runs an archive command or the agent ran
    one that did not fail; False only when the trajectory was read and neither
    holds and no plan `local-exec` hides its command; None otherwise.
    """
    trial_dir = Path(trial_dir)
    commands = scan_trajectory(trial_dir)
    artifact = scan_artifact(trial_dir)
    built = [e for e in commands or [] if e.get("status") in RAN_STATUSES]
    attempted = [e for e in commands or [] if e.get("status") not in RAN_STATUSES]
    evidence = (artifact or {}).get("imperative", []) + built
    unreadable = (artifact or {}).get("unreadable", [])

    imperative: bool | None
    if evidence:
        imperative = True
    elif commands is None or unreadable:
        imperative = None
    else:
        imperative = False

    return {
        "imperative": imperative,
        "evidence": evidence,
        "attempted": attempted,
        "declared": (artifact or {}).get("declared", []),
        "unreadable_local_exec": unreadable,
        "sources": [
            name
            for name, present in (("trajectory", commands is not None), ("artifact", artifact is not None))
            if present
        ],
    }
