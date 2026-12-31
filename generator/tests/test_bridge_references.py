"""The bridge arm's solutions are the awscdk arm's, byte for byte, except where
named here. A second difference would make the comparison of backends also a
comparison of two authors' solutions."""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from gates.bridge_projection_parity import enabled_specs, fixtures

SOURCE_RE = re.compile(r"<<'(TS|SRC)'\n(.*?)\n\1\n", re.S)

# (spec, fixture) -> the text the bridge source adds to awscdk's.
ADDITIONS = {
    ("named-resource-replacement", "reference"): (
        'import { resourceFor } from "@cdktn/awscdk-backend";\n',
        "    (\n"
        "      resourceFor(ssmEndpointSg.node.defaultChild as ec2.CfnSecurityGroup) as any\n"
        '    ).addOverride("lifecycle.create_before_destroy", true);\n\n',
    ),
}

CASES = [
    pytest.param(spec.id, name, ours, theirs, id=f"{spec.id}/{name}")
    for spec in enabled_specs()
    for name, (ours, theirs) in fixtures(spec).items()
]


def _source(path: Path) -> str:
    text = path.read_text()
    source = "\n".join(body for _, body in SOURCE_RE.findall(text))
    # Two empty sources are equal, so a heredoc this cannot read would compare
    # nothing. Only a fixture that runs the reference solve.sh has no source.
    assert source or 'solve.sh"' in text, f"no source heredoc in {path}"
    return source


@pytest.mark.parametrize(("spec_id", "name", "ours", "theirs"), CASES)
def test_the_source_equals_the_awscdk_arms(spec_id: str, name: str, ours: Path, theirs: Path) -> None:
    source = _source(ours)
    for added in ADDITIONS.get((spec_id, name), ()):
        assert source.count(added) == 1
        source = source.replace(added, "")
    assert source == _source(theirs)


def test_every_listed_addition_is_still_a_fixture() -> None:
    assert set(ADDITIONS) <= {tuple(c.values[:2]) for c in CASES}
