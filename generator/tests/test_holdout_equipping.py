"""generator/tests/test_holdout_equipping.py -- unit coverage for
generator/gen.py::enforce_no_holdout_equipping (DECISIONS.md Amendment 10):
the generator must hard-fail `make gen` if a HOLDOUT-split scenario's
generated task directory ever contains tuned-equipping material (skill/MCP/
plugin config, the same shapes gates/equipping.py's own equipping-hash
discovery already recognizes).

Uses synthetic task_dir trees under tmp_path (no real spec/generation
needed -- enforce_no_holdout_equipping only reads generated arm dirs off
disk and consults specs/split.yaml via split.spec_group), plus a fake
Spec-like stand-in (only `.id` is read).
"""

from __future__ import annotations

from dataclasses import dataclass

import equipping as equipping_material
import pytest
from gen import (
    HoldoutEquippingViolation,
    enforce_no_holdout_equipping,
    refuse_holdout_equipping_optin,
)


@dataclass
class _FakeSpec:
    id: str


@dataclass
class _FakeEquipping:
    levels: list


@dataclass
class _FakeOptInSpec:
    """`refuse_holdout_equipping_optin` reads only `.id` and `.equipping.levels`."""

    id: str
    equipping: _FakeEquipping


def _make_arm_dir(root, name: str) -> object:
    d = root / name
    d.mkdir(parents=True)
    (d / "instruction.md").write_text("Do the thing.\n")
    return d


class TestHoldoutBlocksEquipping:
    def test_holdout_scenario_with_mcp_config_raises(self, tmp_path):
        arm_dir = _make_arm_dir(tmp_path, "awscdk")
        (arm_dir / "mcp.json").write_text("{}")
        spec = _FakeSpec(id="sfn-jsonata")  # real holdout scenario, specs/split.yaml
        with pytest.raises(HoldoutEquippingViolation) as exc:
            enforce_no_holdout_equipping(spec, {"awscdk": arm_dir})
        assert "sfn-jsonata" in str(exc.value)
        assert "mcp.json" in str(exc.value)

    def test_holdout_scenario_with_skills_dir_raises(self, tmp_path):
        arm_dir = _make_arm_dir(tmp_path, "hcl_raw")
        skill_dir = arm_dir / "skills" / "iac-helper"
        skill_dir.mkdir(parents=True)
        (skill_dir / "SKILL.md").write_text("# iac-helper\n")
        # Slice G (2026-08-06): specs/apigw-redeploy.yaml's addition shifted
        # the 60/40 train/holdout cutoff (specs/split.yaml) -- s3-lambda-
        # log-retention moved train->holdout to holdout->train under the
        # new 5-scenario ranking (ordinary scenario additions shift the
        # cutoff over the existing ranking; see generator/split.py's own
        # docstring). Switched to sfn-jsonata, which stayed holdout across
        # that re-split, matching every other holdout-scenario test in this
        # file (see e.g. line 38 above).
        spec = _FakeSpec(id="sfn-jsonata")  # real holdout scenario, specs/split.yaml
        with pytest.raises(HoldoutEquippingViolation) as exc:
            enforce_no_holdout_equipping(spec, {"hcl_raw": arm_dir})
        assert "skills/iac-helper/SKILL.md" in str(exc.value)

    def test_holdout_scenario_with_plugin_config_raises(self, tmp_path):
        arm_dir = _make_arm_dir(tmp_path, "terraconstructs")
        (arm_dir / "plugins.json").write_text("{}")
        spec = _FakeSpec(id="sfn-jsonata")
        with pytest.raises(HoldoutEquippingViolation):
            enforce_no_holdout_equipping(spec, {"terraconstructs": arm_dir})

    def test_offending_file_named_per_arm(self, tmp_path):
        awscdk_dir = _make_arm_dir(tmp_path, "awscdk")
        hcl_dir = _make_arm_dir(tmp_path, "hcl_raw")
        (hcl_dir / "mcp.json").write_text("{}")
        spec = _FakeSpec(id="sfn-jsonata")
        with pytest.raises(HoldoutEquippingViolation) as exc:
            enforce_no_holdout_equipping(spec, {"awscdk": awscdk_dir, "hcl_raw": hcl_dir})
        assert "hcl_raw:" in str(exc.value)


class TestHoldoutPointer:
    """The one level a holdout spec may carry, and only with the committed text."""

    REL = "environment/equipping/workspace-instructions.md"

    def _arm_dir(self, root, name: str, text: bytes):
        d = _make_arm_dir(root, name)
        (d / self.REL).parent.mkdir(parents=True)
        (d / self.REL).write_bytes(text)
        return d

    def _committed(self) -> bytes:
        return equipping_material.workspace_instructions_text("terraconstructs", "pointer")

    def test_the_committed_text_is_allowed(self, tmp_path):
        d = self._arm_dir(tmp_path, "apigw-redeploy-terraconstructs-pointer", self._committed())
        enforce_no_holdout_equipping(_FakeSpec(id="apigw-redeploy"), {"terraconstructs": d})

    def test_an_edited_text_raises(self, tmp_path):
        d = self._arm_dir(
            tmp_path, "apigw-redeploy-terraconstructs-pointer", self._committed() + b"x"
        )
        with pytest.raises(HoldoutEquippingViolation, match="workspace-instructions.md"):
            enforce_no_holdout_equipping(_FakeSpec(id="apigw-redeploy"), {"terraconstructs": d})

    def test_the_text_in_a_bare_task_raises(self, tmp_path):
        d = self._arm_dir(tmp_path, "apigw-redeploy-terraconstructs", self._committed())
        with pytest.raises(HoldoutEquippingViolation):
            enforce_no_holdout_equipping(_FakeSpec(id="apigw-redeploy"), {"terraconstructs": d})

    def test_a_skill_beside_it_still_raises(self, tmp_path):
        d = self._arm_dir(tmp_path, "apigw-redeploy-terraconstructs-pointer", self._committed())
        (d / "environment/equipping/mcp.json").write_text("{}")
        with pytest.raises(HoldoutEquippingViolation, match="mcp.json"):
            enforce_no_holdout_equipping(_FakeSpec(id="apigw-redeploy"), {"terraconstructs": d})

    def test_opt_in(self):
        refuse_holdout_equipping_optin(
            _FakeOptInSpec(id="apigw-redeploy", equipping=_FakeEquipping(levels=["pointer"]))
        )
        with pytest.raises(HoldoutEquippingViolation, match="'tuned'"):
            refuse_holdout_equipping_optin(
                _FakeOptInSpec(
                    id="apigw-redeploy", equipping=_FakeEquipping(levels=["pointer", "tuned"])
                )
            )


class TestTrainAndUnknownAreSilent:
    def test_train_scenario_with_equipping_is_allowed(self, tmp_path):
        arm_dir = _make_arm_dir(tmp_path, "awscdk")
        (arm_dir / "mcp.json").write_text("{}")
        spec = _FakeSpec(id="ecs-swappiness")  # real train scenario
        enforce_no_holdout_equipping(spec, {"awscdk": arm_dir})  # must not raise

    def test_unclassified_scenario_is_allowed(self, tmp_path):
        arm_dir = _make_arm_dir(tmp_path, "awscdk")
        (arm_dir / "mcp.json").write_text("{}")
        spec = _FakeSpec(id="some-future-scenario-not-in-split-yaml-yet")
        enforce_no_holdout_equipping(spec, {"awscdk": arm_dir})  # must not raise

    def test_holdout_scenario_with_no_equipping_is_allowed(self, tmp_path):
        arm_dir = _make_arm_dir(tmp_path, "awscdk")
        spec = _FakeSpec(id="sfn-jsonata")
        enforce_no_holdout_equipping(spec, {"awscdk": arm_dir})  # must not raise

    def test_holdout_scenario_with_unrelated_files_is_allowed(self, tmp_path):
        arm_dir = _make_arm_dir(tmp_path, "awscdk")
        (arm_dir / "task.toml").write_text("[metadata]\n")
        (arm_dir / "notes.md").write_text("not equipping\n")
        spec = _FakeSpec(id="sfn-jsonata")
        enforce_no_holdout_equipping(spec, {"awscdk": arm_dir})  # must not raise


class TestHoldoutCannotOptIn:
    """The refusal on the DECLARATION, before `generate()` writes anything -- so a
    `make gen` on a holdout spec that opts in cannot leave a half-built violation
    for the generated-tree check to find."""

    def test_holdout_spec_declaring_a_level_raises(self):
        spec = _FakeOptInSpec(id="sfn-jsonata", equipping=_FakeEquipping(levels=["tuned"]))
        with pytest.raises(HoldoutEquippingViolation) as exc:
            refuse_holdout_equipping_optin(spec)
        assert "sfn-jsonata" in str(exc.value) and "HOLDOUT" in str(exc.value)

    def test_holdout_spec_declaring_no_level_is_silent(self):
        refuse_holdout_equipping_optin(
            _FakeOptInSpec(id="sfn-jsonata", equipping=_FakeEquipping(levels=[]))
        )

    def test_train_spec_declaring_a_level_is_silent(self):
        refuse_holdout_equipping_optin(
            _FakeOptInSpec(
                id="s3-bucket-hardening-decomposition",
                equipping=_FakeEquipping(levels=["tuned", "tuned-stale"]),
            )
        )
