"""Drop ``AWS::RefactorSpaces::Environment`` from aws-bench's fast-scan, in-process.

Refactor Spaces closed to new customers on 2025-11-07; ``ListEnvironments``
answers ``403 ForbiddenException`` on every account never onboarded, and the
pinned aws-bench fails environment verification closed on that lister failure.
No account can create the resource, so skipping the type cannot hide an orphan.

Two seams, both module globals of the pinned package, both held to its shape by
``cdktn_bench/tests/test_fastscan_patch.py``:

- ``lister_registry.DISABLED_LISTERS`` gains the lister, so the host scan never
  calls it.
- ``FastScanManager.project`` drops the lister's raw key before projection. The
  default backend scans in a Lambda zipped from the installed package, which
  still calls the lister; every backend projects on the host through this method.

Why, coverage and removal condition: docs/runner.md "Fast-scan patch".
"""

from __future__ import annotations

from dataclasses import replace

from aws_bench.resource_management.fastscan import manager as fastscan_manager
from aws_bench.resource_management.fastscan.listers import lister_registry
from aws_bench.resource_management.fastscan.models import FastScanResult

__all__ = ["CFN_TYPE", "LISTER", "install"]

#: ``(service, op)`` as aws-bench keys a simple lister; the raw scan key is ``service:op``.
LISTER: tuple[str, str] = ("migration-hub-refactor-spaces", "list_environments")
CFN_TYPE = "AWS::RefactorSpaces::Environment"
_RAW_KEY = f"{LISTER[0]}:{LISTER[1]}"
_MARK = "_cdktn_drops_refactor_spaces"


def _without_lister(raw: FastScanResult) -> FastScanResult:
    return replace(
        raw,
        discovered={k: v for k, v in raw.discovered.items() if k != _RAW_KEY},
        failed={k: v for k, v in raw.failed.items() if k != _RAW_KEY},
        empty={k for k in raw.empty if k != _RAW_KEY},
    )


def install() -> None:
    """Apply both seams once. Raises RuntimeError when the pinned package no
    longer has the shape they patch, so a pin bump fails at start-up rather
    than running an unpatched scan."""
    disabled = getattr(lister_registry, "DISABLED_LISTERS", None)
    if not isinstance(disabled, frozenset):
        raise RuntimeError(
            "aws_bench fastscan lister_registry.DISABLED_LISTERS is no longer a frozenset; "
            "re-check cdktn_bench/fastscan_patch.py against the pinned aws-bench"
        )
    lister_registry.DISABLED_LISTERS = disabled | {LISTER}

    cls = fastscan_manager.FastScanManager
    current = cls.__dict__.get("project")
    if not isinstance(current, staticmethod):
        raise RuntimeError(
            "aws_bench FastScanManager.project is no longer a staticmethod; "
            "re-check cdktn_bench/fastscan_patch.py against the pinned aws-bench"
        )
    if getattr(current.__func__, _MARK, False):
        return
    upstream = current.__func__

    def project(raw: FastScanResult, scannable_types: list[str]):
        return upstream(_without_lister(raw), scannable_types)

    setattr(project, _MARK, True)
    project.__doc__ = upstream.__doc__
    cls.project = staticmethod(project)
