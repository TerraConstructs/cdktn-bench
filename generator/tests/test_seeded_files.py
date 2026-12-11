"""`seeded_files` text and binary entries (specs/SCHEMA.md §2.5).

A binary artifact seeded as text (a "zip" holding one line of prose) reads as
broken to an agent that opens it; `content_base64` writes the exact bytes.
"""

from __future__ import annotations

import base64
import io
import zipfile
from pathlib import Path
from types import SimpleNamespace

import pytest
from pydantic import ValidationError

import gen
from spec_model import SeededFile, load_spec

REPO_ROOT = Path(__file__).resolve().parents[2]
RAW = bytes(range(256))


def test_content_base64_is_written_as_raw_bytes_read_only(tmp_path: Path) -> None:
    entry = SeededFile(path="pkg/blob.bin", content_base64=base64.b64encode(RAW).decode())
    gen.write_seeded_files(SimpleNamespace(seeded_files=[entry]), tmp_path)
    dest = tmp_path / "pkg" / "blob.bin"
    assert dest.read_bytes() == RAW
    assert dest.stat().st_mode & 0o777 == 0o444


def test_text_content_is_written_as_utf8_unchanged(tmp_path: Path) -> None:
    entry = SeededFile(path="docs/a.md", content="naïve\n")
    gen.write_seeded_files(SimpleNamespace(seeded_files=[entry]), tmp_path)
    assert (tmp_path / "docs" / "a.md").read_bytes() == "naïve\n".encode()


@pytest.mark.parametrize(
    "fields",
    [{}, {"content": "x", "content_base64": "eA=="}],
    ids=["neither", "both"],
)
def test_exactly_one_content_field(fields: dict) -> None:
    with pytest.raises(ValidationError, match="exactly one of"):
        SeededFile(path="a.bin", **fields)


@pytest.mark.parametrize("value", ["not base64!", "eA="], ids=["alphabet", "padding"])
def test_invalid_base64_is_refused_at_load(value: str) -> None:
    with pytest.raises(ValidationError, match="not valid base64"):
        SeededFile(path="a.bin", content_base64=value)


def test_empty_decoded_content_is_refused() -> None:
    with pytest.raises(ValidationError, match="non-empty"):
        SeededFile(path="a.bin", content_base64="")


def test_apigw_openapi_ships_a_real_lambda_package_on_every_arm() -> None:
    spec = load_spec(REPO_ROOT / "specs" / "apigw-openapi.yaml")
    for arm in spec.arms.enabled_arms():
        package = (
            gen.task_dir(spec, arm) / "environment" / gen.ARM_WORKSPACE_SUBDIR[arm]
            / "lambda" / "placeholder.zip"
        )
        with zipfile.ZipFile(io.BytesIO(package.read_bytes())) as z:
            assert z.testzip() is None
            assert z.namelist() == ["index.js"]
            assert b"exports.handler" in z.read("index.js")
