"""Merge a battery's rows with the rows of its re-runs into one rows dir.

    uv run python metrics/merge_rows.py jobs/<job>/rows jobs/<rerun>/rows ... --out-dir jobs/<job>/rows-merged

The rule, applied per re-run dir in the order given:

1. A re-run row replaces one void (not `valid`) row of the same task: same
   `spec_id`, `arm` and `harness`. A re-run row with no void left to replace is
   refused, since it would silently grow the cell's n.
2. Rows whose starting workspace (`workspace_seed_sha256`) differs are never
   pooled. When a re-run's seed differs from the merged rows' for a spec, every
   row of that spec is replaced by the re-run's rows, on every arm, and the
   replacement is reported.

The seed is the row's own `workspace_seed_sha256` when it carries one, else the
task.toml `[metadata]` value at the row's `oracle_version` commit, which must
therefore be the commit the trials ran at. Input dirs are never modified: each
job keeps its own `rows/`.
"""

from __future__ import annotations

import argparse
import json
import shutil
import subprocess
import sys
import tomllib
from dataclasses import dataclass, field
from pathlib import Path
from collections.abc import Callable
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent

SEED_KEY = "workspace_seed_sha256"
NO_SEED = "(none)"

TaskKey = tuple[str, str, str]
SeedReader = Callable[[dict[str, Any]], str]


class MergeError(ValueError):
    pass


@dataclass
class Row:
    path: Path
    data: dict[str, Any]

    @property
    def task(self) -> TaskKey:
        return self.data["spec_id"], self.data["arm"], self.data["harness"]

    @property
    def void(self) -> bool:
        return self.data.get("validity_class") != "valid"


@dataclass
class MergeLog:
    replaced_voids: list[str] = field(default_factory=list)
    replaced_specs: list[str] = field(default_factory=list)


def task_toml_path(row: dict[str, Any]) -> str:
    suffix = "" if row["harness"] == "empty" else f"-{row['harness']}"
    return f"tasks/{row['scenario']}/{row['spec_id']}-{row['arm']}{suffix}/task.toml"


def git_seed_reader(repo: Path = REPO_ROOT) -> SeedReader:
    cache: dict[tuple[str, str], str] = {}

    def read(row: dict[str, Any]) -> str:
        if row.get(SEED_KEY):
            return row[SEED_KEY]
        key = (row.get("oracle_version") or "", task_toml_path(row))
        if key not in cache:
            proc = subprocess.run(
                ["git", "-C", str(repo), "show", f"{key[0]}:{key[1]}"],
                capture_output=True,
                text=True,
                check=False,
            )
            if proc.returncode != 0:
                raise MergeError(
                    f"cannot read {key[1]} at oracle_version {key[0]!r}: {proc.stderr.strip()} "
                    "-- fetch that commit, or name the spec in --replace-spec / --same-seed"
                )
            meta = tomllib.loads(proc.stdout).get("metadata") or {}
            cache[key] = meta.get(SEED_KEY) or NO_SEED
        return cache[key]

    return read


def load_dir(rows_dir: Path) -> list[Row]:
    rows = []
    for path in sorted(rows_dir.glob("*.json")):
        data = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            raise MergeError(f"{path}: expected one row object per file")
        for key in ("spec_id", "arm", "harness", "trial_id"):
            if not data.get(key):
                raise MergeError(f"{path}: row has no {key}")
        rows.append(Row(path, data))
    return rows


def _seeds(rows: list[Row], read_seed: SeedReader) -> dict[TaskKey, set[str]]:
    seeds: dict[TaskKey, set[str]] = {}
    for r in rows:
        seeds.setdefault(r.task, set()).add(read_seed(r.data))
    return seeds


def merge(
    base: list[Row],
    reruns: list[list[Row]],
    read_seed: SeedReader,
    *,
    replace_specs: frozenset[str] = frozenset(),
    same_seed_specs: frozenset[str] = frozenset(),
) -> tuple[list[Row], MergeLog]:
    merged = list(base)
    log = MergeLog()
    for rerun in reruns:
        for spec in sorted({r.task[0] for r in rerun}):
            incoming = [r for r in rerun if r.task[0] == spec]
            current = [r for r in merged if r.task[0] == spec]
            whole = spec in replace_specs
            if not whole and spec not in same_seed_specs and current:
                have = _seeds(current, read_seed)
                new = _seeds(incoming, read_seed)
                whole = any(
                    task in have and seeds != have[task] for task, seeds in new.items()
                )
            if whole:
                merged = [r for r in merged if r.task[0] != spec] + incoming
                log.replaced_specs.append(
                    f"{spec}: {len(current)} row(s) replaced by {len(incoming)} re-run row(s) "
                    "(starting workspace differs)"
                )
                continue
            for new_row in incoming:
                void = next((r for r in merged if r.task == new_row.task and r.void), None)
                if void is None:
                    raise MergeError(
                        f"{new_row.path}: no void row of task {'/'.join(new_row.task)} left to "
                        "replace; a re-run only replaces void rows"
                    )
                merged[merged.index(void)] = new_row
                log.replaced_voids.append(f"{void.data['trial_id']} -> {new_row.data['trial_id']}")
    return merged, log


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("base", type=Path, help="The battery's own rows dir.")
    parser.add_argument("reruns", type=Path, nargs="+", help="Re-run rows dirs, oldest first.")
    parser.add_argument("--out-dir", type=Path, required=True)
    parser.add_argument(
        "--replace-spec", action="append", default=[],
        help="Spec id whose rows the re-run replaces whole, whatever the seed lookup says.",
    )
    parser.add_argument(
        "--same-seed", action="append", default=[],
        help="Spec id whose starting workspace is known unchanged; skips the seed lookup.",
    )
    args = parser.parse_args(argv)

    inputs = {p.resolve() for p in [args.base, *args.reruns]}
    if args.out_dir.resolve() in inputs:
        parser.error("--out-dir must not be an input dir")
    try:
        merged, log = merge(
            load_dir(args.base),
            [load_dir(d) for d in args.reruns],
            git_seed_reader(),
            replace_specs=frozenset(args.replace_spec),
            same_seed_specs=frozenset(args.same_seed),
        )
    except MergeError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2

    if args.out_dir.exists():
        stale = list(args.out_dir.glob("*.json"))
        if stale:
            print(f"error: {args.out_dir} already holds {len(stale)} row file(s)", file=sys.stderr)
            return 2
    names = [r.path.name for r in merged]
    dupes = sorted({n for n in names if names.count(n) > 1})
    if dupes:
        print(f"error: two merged rows share a file name: {dupes}", file=sys.stderr)
        return 2
    args.out_dir.mkdir(parents=True, exist_ok=True)
    for r in merged:
        shutil.copyfile(r.path, args.out_dir / r.path.name)

    for line in log.replaced_specs:
        print(f"whole spec replaced: {line}")
    print(f"void rows replaced: {len(log.replaced_voids)}")
    for line in log.replaced_voids:
        print(f"  {line}")
    n_void = sum(1 for r in merged if r.void)
    print(f"rows written: {len(merged)} ({n_void} still void) to {args.out_dir}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
