"""Task-name parsing of the batch row emitter, against the generated tasks."""

from __future__ import annotations

from pathlib import Path

import pytest

from metrics.emit_job_rows import REPO_ROOT, split_task_name


@pytest.mark.parametrize(
    ("basename", "expected"),
    [
        ("apigw-openapi-hcl-raw", ("apigw-openapi", "hcl-raw")),
        ("apigw-openapi-hcl-modules", ("apigw-openapi", "hcl-modules")),
        ("sfn-jsonata-awscdk-tuned", ("sfn-jsonata", "awscdk")),
        ("sfn-jsonata-terraconstructs-tuned-stale", ("sfn-jsonata", "terraconstructs")),
        ("ecs-swappiness-terraconstructs-pointer", ("ecs-swappiness", "terraconstructs")),
        ("smoke", None),
        ("no-such-spec-awscdk", None),
    ],
)
def test_split_task_name(basename: str, expected: tuple[str, str] | None) -> None:
    assert split_task_name(basename) == expected


def test_every_generated_task_but_smoke_parses() -> None:
    names = {p.parent.name for p in (REPO_ROOT / "tasks").glob("*/*/task.toml")}
    unparsed = sorted(n for n in names if split_task_name(n) is None)
    assert unparsed == ["smoke"]
