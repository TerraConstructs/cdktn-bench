"""Every trial records the aws-bench and Harbor releases that ran it.

``gates/emit_result.py::read_runner`` puts this on the row (DECISIONS.md
Amendment 59, the runner version on every row); nothing else records the
aws-bench git rev at trial time.
"""

from __future__ import annotations

import asyncio
import importlib.metadata
import json
import tomllib
from pathlib import Path

import pytest

from cdktn_bench.tests.conftest import make_trial_config
from cdktn_bench.trial import (
    RUNNER_RECORD_NAME,
    CdktnTrial,
    runner_versions,
    write_runner_record,
)

REPO_ROOT = Path(__file__).resolve().parents[2]


def _create(task_dir: Path, trials_dir: Path, name: str):
    return asyncio.run(CdktnTrial.create(make_trial_config(task_dir, trials_dir, trial_name=name)))


@pytest.mark.parametrize("fixture", ["singlestep_task_dir", "multistep_task_dir"])
def test_both_trial_shapes_write_the_record_into_the_trial_dir(
    fixture: str, request: pytest.FixtureRequest, tmp_path: Path, no_account_manager: None
) -> None:
    trial = _create(request.getfixturevalue(fixture), tmp_path, "t")
    record = json.loads((trial.paths.trial_dir / RUNNER_RECORD_NAME).read_text())
    assert record == runner_versions()


def test_record_is_outside_every_container_mount(
    singlestep_task_dir: Path, tmp_path: Path, no_account_manager: None
) -> None:
    trial = _create(singlestep_task_dir, tmp_path, "t")
    record_path = trial.paths.trial_dir / RUNNER_RECORD_NAME
    for mounted in (trial.paths.agent_dir, trial.paths.verifier_dir, trial.paths.artifacts_dir):
        assert mounted not in record_path.parents


def test_installed_runner_is_the_locked_git_rev() -> None:
    """The record is read from the running install, which ``uv.lock`` pins."""
    lock = tomllib.loads((REPO_ROOT / "uv.lock").read_text())
    (aws_bench,) = [p for p in lock["package"] if p["name"] == "aws-bench"]
    (harbor,) = [p for p in lock["package"] if p["name"] == "harbor"]
    locked_rev = aws_bench["source"]["git"].rsplit("#", 1)[1]

    versions = runner_versions()
    assert versions["aws_bench"] == {"version": aws_bench["version"], "rev": locked_rev}
    assert versions["harbor"] == {"version": harbor["version"]}


def test_a_non_vcs_install_records_no_rev(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    class _Dist:
        version = "9.9.9"

        def read_text(self, name: str) -> str | None:
            return json.dumps({"url": "file:///src", "dir_info": {"editable": True}})

    monkeypatch.setattr(importlib.metadata, "distribution", lambda name: _Dist())
    record = write_runner_record(tmp_path / "trial")
    assert record["aws_bench"] == {"version": "9.9.9", "rev": None}
    assert json.loads((tmp_path / "trial" / RUNNER_RECORD_NAME).read_text()) == record


def test_a_missing_distribution_records_nulls(monkeypatch: pytest.MonkeyPatch) -> None:
    def _missing(name: str):
        raise importlib.metadata.PackageNotFoundError(name)

    monkeypatch.setattr(importlib.metadata, "distribution", _missing)
    assert runner_versions() == {
        "aws_bench": {"version": None, "rev": None},
        "harbor": {"version": None},
    }
