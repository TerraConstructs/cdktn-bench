"""The fast-scan patch against the pinned aws-bench's registration shape.

Each test fails when the pinned package changes a shape the patch relies on:
the lister's data row, the disabled-lister set, the module global
``all_listers`` reads, the raw scan key, or the host projection every backend
goes through.
"""

from __future__ import annotations

import inspect

import pytest
from aws_bench.resource_management.fastscan import lambda_scanner, manager
from aws_bench.resource_management.fastscan.listers import lister_registry
from aws_bench.resource_management.fastscan.listers.simple_listers import SIMPLE_LISTERS
from aws_bench.resource_management.fastscan.models import FastScanResult

from cdktn_bench import cli  # noqa: F401 - importing the CLI installs the patch
from cdktn_bench import fastscan_patch

KEY = "%s:%s" % fastscan_patch.LISTER


def test_the_pinned_package_registers_the_lister_as_one_simple_row() -> None:
    rows = [r for r in SIMPLE_LISTERS if (r.service, r.op) == fastscan_patch.LISTER]
    assert len(rows) == 1, "the Refactor Spaces lister row moved or multiplied"
    assert rows[0].cfn_type == fastscan_patch.CFN_TYPE
    assert not [
        r for r in SIMPLE_LISTERS
        if r.service == fastscan_patch.LISTER[0] and (r.service, r.op) != fastscan_patch.LISTER
    ], "another lister on the same service would still reach the closed API"


def test_all_listers_reads_the_disabled_set_from_its_module_global() -> None:
    source = inspect.getsource(lister_registry.all_listers)
    assert "not in DISABLED_LISTERS" in source


def test_the_host_scan_no_longer_runs_the_lister() -> None:
    assert fastscan_patch.LISTER in lister_registry.DISABLED_LISTERS
    assert not [
        x for x in lister_registry.all_listers() if (x.service, x.op) == fastscan_patch.LISTER
    ]


def test_every_backend_projects_through_the_patched_method() -> None:
    assert "FastScanManager.project(raw, types)" in inspect.getsource(
        lambda_scanner.LambdaScanner.scan_resources
    )
    assert "self.project(raw, scannable_types)" in inspect.getsource(
        manager.FastScanManager.scan_resources
    )


def _forbidden() -> FastScanResult:
    return FastScanResult(
        discovered={"sqs:list_queues": ["https://queue"]},
        failed={KEY: "ForbiddenException"},
        empty={"sns:list_topics"},
    )


def test_the_forbidden_lister_no_longer_reaches_the_projected_result() -> None:
    result = manager.FastScanManager.project(_forbidden(), [fastscan_patch.CFN_TYPE])
    assert not [t for t in result.failed if "refactor" in t.lower()], result.failed
    assert result.detected, "the other listers' results must survive the filter"


def test_without_the_patch_the_same_scan_fails_the_type(monkeypatch: pytest.MonkeyPatch) -> None:
    """The control: the pinned registry and projection alone fail the type, so
    the test above passes because of the patch."""
    monkeypatch.setattr(
        lister_registry, "DISABLED_LISTERS",
        lister_registry.DISABLED_LISTERS - {fastscan_patch.LISTER},
    )
    cells = manager.FastScanManager.__dict__["project"].__func__.__closure__ or ()
    original = next(c.cell_contents for c in cells if inspect.isfunction(c.cell_contents))
    result = original(_forbidden(), [fastscan_patch.CFN_TYPE])
    assert result.failed.get(fastscan_patch.CFN_TYPE) == "ForbiddenException"


def test_install_is_idempotent() -> None:
    before = manager.FastScanManager.__dict__["project"]
    fastscan_patch.install()
    assert manager.FastScanManager.__dict__["project"] is before


def test_install_refuses_a_changed_registry(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(lister_registry, "DISABLED_LISTERS", set())
    with pytest.raises(RuntimeError, match="DISABLED_LISTERS"):
        fastscan_patch.install()
