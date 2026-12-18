"""Tests for metrics/merge_rows.py: re-run rows replace void rows of the same
task, and a changed starting workspace replaces the whole spec."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from metrics.merge_rows import (
    MergeError,
    Row,
    git_seed_reader,
    main,
    merge,
    task_toml_path,
)


def row(trial: str, spec: str = "s", arm: str = "hcl-raw", valid: bool = True, seed: str = "A") -> Row:
    data = {
        "trial_id": trial,
        "spec_id": spec,
        "arm": arm,
        "harness": "empty",
        "scenario": "anchor",
        "oracle_version": "abc1234",
        "validity_class": "valid" if valid else "invalid-infra",
        "workspace_seed_sha256": seed,
    }
    return Row(Path(f"{trial}.row.json"), data)


def seed_of(data: dict) -> str:
    return data["workspace_seed_sha256"]


def ids(rows: list[Row]) -> list[str]:
    return [r.data["trial_id"] for r in rows]


def test_rerun_replaces_a_void_of_the_same_task() -> None:
    base = [row("a1"), row("a2", valid=False), row("b1", arm="awscdk", valid=False)]
    merged, log = merge(base, [[row("r1")]], seed_of)
    assert ids(merged) == ["a1", "r1", "b1"]
    assert log.replaced_voids == ["a2 -> r1"]
    assert log.replaced_specs == []


def test_rerun_without_a_void_is_refused() -> None:
    with pytest.raises(MergeError, match="no void row"):
        merge([row("a1")], [[row("r1")]], seed_of)


def test_rerun_of_another_arm_does_not_take_its_void() -> None:
    with pytest.raises(MergeError, match="no void row"):
        merge([row("a1", arm="awscdk", valid=False)], [[row("r1")]], seed_of)


def test_chained_reruns_apply_in_order() -> None:
    base = [row("a1", valid=False)]
    merged, _ = merge(base, [[row("r1", valid=False)], [row("r2")]], seed_of)
    assert ids(merged) == ["r2"]


def test_changed_seed_replaces_the_whole_spec_on_every_arm() -> None:
    base = [row("a1"), row("a2", valid=False), row("b1", arm="awscdk"), row("o1", spec="other")]
    merged, log = merge(base, [[row("r1", seed="B"), row("r2", seed="B")]], seed_of)
    assert ids(merged) == ["o1", "r1", "r2"]
    assert log.replaced_specs and log.replaced_specs[0].startswith("s: 3 row(s) replaced by 2")


def test_replace_spec_and_same_seed_overrides() -> None:
    base = [row("a1"), row("a2", valid=False)]
    merged, log = merge(base, [[row("r1")]], seed_of, replace_specs=frozenset({"s"}))
    assert ids(merged) == ["r1"] and log.replaced_specs
    merged, log = merge(base, [[row("r1", seed="B")]], seed_of, same_seed_specs=frozenset({"s"}))
    assert ids(merged) == ["a1", "r1"] and not log.replaced_specs


def test_spec_absent_from_the_battery_is_refused() -> None:
    with pytest.raises(MergeError, match="no void row"):
        merge([row("a1")], [[row("n1", spec="new")]], seed_of)


def test_task_toml_path_carries_the_level_suffix() -> None:
    d = row("a").data
    assert task_toml_path(d) == "tasks/anchor/s-hcl-raw/task.toml"
    assert task_toml_path({**d, "harness": "tuned-stale"}) == "tasks/anchor/s-hcl-raw-tuned-stale/task.toml"


def test_git_seed_reader_prefers_the_rows_own_seed(tmp_path: Path) -> None:
    assert git_seed_reader(tmp_path)(row("a", seed="X").data) == "X"


def test_git_seed_reader_names_the_missing_commit(tmp_path: Path) -> None:
    data = {**row("a").data}
    del data["workspace_seed_sha256"]
    with pytest.raises(MergeError, match="abc1234"):
        git_seed_reader(tmp_path)(data)


def write_rows(d: Path, rows: list[Row]) -> Path:
    d.mkdir(parents=True)
    for r in rows:
        (d / r.path.name).write_text(json.dumps(r.data))
    return d


def test_cli_writes_merged_dir_and_leaves_inputs(tmp_path: Path, capsys) -> None:
    base = write_rows(tmp_path / "base", [row("a1"), row("a2", valid=False)])
    rerun = write_rows(tmp_path / "rerun", [row("r1")])
    out = tmp_path / "out"
    assert main([str(base), str(rerun), "--out-dir", str(out), "--same-seed", "s"]) == 0
    assert sorted(p.name for p in out.iterdir()) == ["a1.row.json", "r1.row.json"]
    assert sorted(p.name for p in base.iterdir()) == ["a1.row.json", "a2.row.json"]
    assert "void rows replaced: 1" in capsys.readouterr().out
    assert main([str(base), str(rerun), "--out-dir", str(out), "--same-seed", "s"]) == 2


def test_cli_refuses_out_dir_equal_to_an_input(tmp_path: Path) -> None:
    base = write_rows(tmp_path / "base", [row("a1")])
    with pytest.raises(SystemExit):
        main([str(base), str(base), "--out-dir", str(base)])
