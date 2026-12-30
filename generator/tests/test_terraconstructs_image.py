"""generator/tests/test_terraconstructs_image.py — the terraconstructs arm's
provider mirror against the bindings its lockfile installs.

The image resolves Terraform providers from its filesystem mirror only, so a
provider the library can synthesize and the mirror lacks fails `terraform init`
for a correct solution. Everything here reads files; that the bindings really
emit the versions the comments state is checked against the installed packages
by `arms/terraconstructs/environment/preflight.sh` (`make preflight`).
"""

from __future__ import annotations

import json
import re
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent.parent
ENVIRONMENT = REPO_ROOT / "arms" / "terraconstructs" / "environment"
PACKAGES = json.loads((ENVIRONMENT / "app" / "package-lock.json").read_text())["packages"]
MIRROR_TF = (ENVIRONMENT / "mirror-src" / "main.tf").read_text()
PREFLIGHT = (ENVIRONMENT / "preflight.sh").read_text()

BINDING_PREFIX = "@cdktn/provider-"
ENTRY_RE = re.compile(
    r'^ +([a-z0-9-]+) = \{\n +source += "([^"]+)"\n +version += "([^"]+)"\n +\}$', re.M
)
EMITS_RE = re.compile(r"^ +// @cdktn/provider-([a-z0-9-]+) (\S+) emits (\S+) (\S+)$", re.M)

# The one binding whose provider the mirror deliberately omits. Only Docker image
# assets synthesize it, and building one needs a Docker daemon no arm's agent
# container has. An exception list of exactly one, as in test_hcl_modules_image.py:
# a second entry has to be argued here.
NOT_MIRRORED = {"docker": "kreuzwerker/docker"}

# local name -> (source, version)
MIRRORED = {name: (source, version) for name, source, version in ENTRY_RE.findall(MIRROR_TF)}
# local name -> (binding version, source, version)
EMITTED = {name: rest for name, *rest in EMITS_RE.findall(MIRROR_TF)}


def _library_bindings() -> set[str]:
    """Provider names of every binding terraconstructs declares, from the
    lockfile's copy of its published package metadata."""
    library = PACKAGES["node_modules/terraconstructs"]
    declared = {**library.get("dependencies", {}), **library.get("peerDependencies", {})}
    return {n.removeprefix(BINDING_PREFIX) for n in declared if n.startswith(BINDING_PREFIX)}


def test_the_mirror_carries_every_provider_the_library_can_emit_but_the_excluded_one() -> None:
    bindings = _library_bindings()
    assert "aws" in bindings, "no provider binding found in terraconstructs' lockfile entry"
    expected = bindings - set(NOT_MIRRORED)
    assert set(MIRRORED) == expected, (
        f"no mirror entry: {sorted(expected - set(MIRRORED))}; "
        f"excluded or no binding: {sorted(set(MIRRORED) - expected)}"
    )


def test_the_excluded_provider_is_still_one_the_library_can_emit() -> None:
    """If terraconstructs drops the binding, the exclusion is deleted."""
    assert set(NOT_MIRRORED) <= _library_bindings()


def test_preflight_excludes_the_same_provider() -> None:
    declared = re.findall(r"^const NOT_MIRRORED = (\[.*\]);$", PREFLIGHT, re.M)
    assert [json.loads(d) for d in declared] == [sorted(NOT_MIRRORED.values())]


def test_every_mirror_entry_is_stated_for_the_installed_binding() -> None:
    """The lockfile does not record which provider version a binding emits, so
    each entry's comment names the binding version it was read from. A binding
    bump fails here until the entry is read again."""
    assert set(EMITTED) == set(MIRRORED)
    for name, (binding_version, source, version) in EMITTED.items():
        installed = PACKAGES[f"node_modules/{BINDING_PREFIX}{name}"]["version"]
        assert binding_version == installed, f"{name}: lockfile installs {installed}"
        assert (source, version) == MIRRORED[name], name
