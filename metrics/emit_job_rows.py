"""Emit one result row per trial of a job run, ready for tokens_to_green.py.

    uv run python metrics/emit_job_rows.py jobs/<job>/<run> --out-dir <rows>

Everything a row needs is read from the trial's own ``config.json`` and the
task directory it names; nothing is passed by hand, so a row cannot be
labelled with another trial's arm, spec or model. A trial whose task has no
arm suffix (the smoke task) is skipped and reported. Exit status is non-zero
when any row fails to build or to validate against the result schema; an
invalid-class row that validates is a normal outcome and is kept.
"""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT))

from gates.audit import KNOWN_ARMS  # noqa: E402
from gates.emit_result import (  # noqa: E402
    build_result_record,
    harness_for_task,
    read_budget,
    to_result_row,
)
from metrics.validate_result import validate_result  # noqa: E402

# Longest arm first, so `hcl-raw` is never read as a spec ending in `-hcl`.
_ARM_SUFFIX = re.compile(
    r"^(?P<spec>.+)-(?P<arm>"
    + "|".join(sorted(map(re.escape, KNOWN_ARMS), key=len, reverse=True))
    + r")(?:-tuned(?:-stale)?|-pointer)?$"
)


def split_task_name(basename: str) -> tuple[str, str] | None:
    """``(spec_id, arm)`` for a generated task directory name, else None.

    The spec id must name a file under ``specs/``: a prefix that merely looks
    like one would give the row a split group no spec declared.
    """
    m = _ARM_SUFFIX.match(basename)
    if not m or not any((REPO_ROOT / "specs").rglob(f"{m['spec']}.yaml")):
        return None
    return m["spec"], m["arm"]


def trial_dirs(run_dir: Path) -> list[Path]:
    return sorted(
        d for d in run_dir.iterdir()
        if d.is_dir() and (d / "config.json").is_file()
    )


def emit_trial(trial_dir: Path, *, oracle_version: str, jobs_dir: Path) -> dict | None:
    cfg = json.loads((trial_dir / "config.json").read_text())
    task_dir = REPO_ROOT / cfg["task"]["path"]
    named = split_task_name(task_dir.name)
    if named is None:
        return None
    spec_id, arm = named
    record = build_result_record(
        str(trial_dir), arm, str(task_dir), f"cdktn-bench-prebuild/{task_dir.name}:dev", {}
    )
    max_iters, max_tokens = read_budget(jobs_dir)
    return to_result_row(
        record,
        model=cfg["agent"]["model_name"],
        harness=harness_for_task(str(task_dir)),
        oracle_version=oracle_version,
        max_iters=max_iters,
        max_tokens=max_tokens,
        # The account the trial ran on; under an account pool
        # (docs/runner.md#scheduling) that is not always the task's own shard.
        scenario=cfg.get("scenario_id") or task_dir.parent.name,
        trial_id=trial_dir.name,
        job_id=jobs_dir.name,
        spec_id=spec_id,
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("run_dir", type=Path, help="jobs/<job>/<timestamp> directory holding the trial dirs.")
    parser.add_argument("--out-dir", type=Path, required=True)
    parser.add_argument(
        "--oracle-version",
        default=None,
        help="Commit the oracles were graded at (default: this checkout's HEAD).",
    )
    args = parser.parse_args(argv)

    oracle_version = args.oracle_version or subprocess.check_output(
        ["git", "-C", str(REPO_ROOT), "rev-parse", "--short", "HEAD"], text=True
    ).strip()
    args.out_dir.mkdir(parents=True, exist_ok=True)

    written = skipped = failed = 0
    for trial in trial_dirs(args.run_dir):
        try:
            row = emit_trial(trial, oracle_version=oracle_version, jobs_dir=args.run_dir.parent)
        except Exception as exc:  # one unreadable trial must not hide the others
            print(f"FAIL {trial.name}: {type(exc).__name__}: {exc}", file=sys.stderr)
            failed += 1
            continue
        if row is None:
            print(f"skip {trial.name}: task has no arm suffix", file=sys.stderr)
            skipped += 1
            continue
        errors = validate_result(row)
        if errors:
            print(f"FAIL {trial.name}: " + "; ".join(errors), file=sys.stderr)
            failed += 1
            continue
        (args.out_dir / f"{trial.name}.row.json").write_text(json.dumps(row, indent=2) + "\n")
        written += 1

    print(f"rows written: {written}, skipped: {skipped}, failed: {failed}")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
