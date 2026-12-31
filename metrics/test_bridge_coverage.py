"""The bridge arm's coverage report cannot make the arm look better than it is."""

from __future__ import annotations

import json

from metrics.bridge_coverage import REPO_ROOT, coverage, load_specs, render, summarise


def row(arm: str, spec: str, reward: float | None, *, form: str = "greenfield", void: bool = False) -> dict:
    return {
        "arm": arm, "spec_id": spec, "scenario_form": form, "reward": reward,
        "validity_class": "invalid-infra" if void else "valid",
        "validity_reason": "verifier voided the trial: bridge-projection:unreadable (in x)" if void else "ok",
    }


COVER = {
    "enabled": [
        {"spec_id": "a", "form": "greenfield", "state": None, "reason": "works"},
        {"spec_id": "b", "form": "greenfield", "state": None, "reason": "works"},
    ],
    "disabled": [
        {"spec_id": "c", "form": "greenfield", "state": "expected_to_fail", "reason": "known limit"},
        {"spec_id": "e", "form": "multi-step", "state": "cannot_express", "reason": "synth refuses"},
        {"spec_id": "d", "form": "greenfield", "state": "not_wired", "reason": "nobody wrote it"},
    ],
}


def enabled_with(state: str) -> dict:
    """COVER with one more enabled spec, `x`, in `state`."""
    extra = {"spec_id": "x", "form": "greenfield", "state": state, "reason": "a prediction"}
    return {**COVER, "enabled": [*COVER["enabled"], extra]}


def test_every_spec_is_reported_with_its_state_and_reason() -> None:
    cover = coverage(load_specs())
    text = render(cover, None)
    assert len(cover["enabled"]) + len(cover["disabled"]) == len(load_specs())
    for entry in [*cover["enabled"], *cover["disabled"]]:
        state = f" [{entry['state']}]" if entry["state"] else ""
        assert f"  {entry['spec_id']}{state}: {entry['reason']}" in text


def test_enabling_a_spec_does_not_drop_its_prediction() -> None:
    cover = enabled_with("expected_to_fail")
    assert "x [expected_to_fail]: a prediction" in render(cover, None)
    without = summarise([row("bridge", "a", 1.0)], cover)["greenfield"]
    assert without["not_green_specs"] == ["x", "c"]
    scored = summarise([row("bridge", "a", 1.0), row("bridge", "x", 0.0)], cover)["greenfield"]
    assert scored["not_green_specs"] == ["c"]
    assert (scored["bridge_green"], scored["bridge_valid"]) == (1, 2)
    voided = summarise([row("bridge", "x", None, void=True)], cover)["greenfield"]
    assert "x" in voided["not_green_specs"], "a void row scores nothing"


def test_a_green_row_the_oracle_cannot_vouch_for_counts_nowhere() -> None:
    rows = [row("bridge", "a", 1.0), row("bridge", "x", 1.0), row("awscdk", "x", 1.0)]
    cell = summarise(rows, enabled_with("cannot_grade"))["greenfield"]
    assert (cell["bridge_green"], cell["bridge_valid"], cell["withheld_rows"]) == (1, 1, 1)
    assert "x" in cell["not_green_specs"]
    assert cell["comparable_specs"]["awscdk vs bridge"] == []


def test_a_spec_the_arm_cannot_pass_lowers_only_its_own_forms_rate() -> None:
    rows = [row("bridge", "a", 1.0), row("bridge", "b", 0.0, form="brownfield")]
    summary = summarise(rows, COVER)
    assert {form: cell["not_green_specs"] for form, cell in summary.items()} == {
        "brownfield": [], "greenfield": ["c"], "multi-step": ["e"],
    }, "not_wired says nothing about the bridge, and a form without rows is still reported"
    text = render(COVER, summary)
    assert "bridge green: 1/1 (100%)" in text
    assert "counting 1 spec(s) without a usable row as not green: 1/2 (50%) (c)" in text
    assert "counting 1 spec(s) without a usable row as not green: 0/1 (0%) (e)" in text


def test_no_number_is_pooled_across_forms() -> None:
    rows = [row("bridge", "a", 1.0), row("bridge", "b", 0.0, form="brownfield")]
    text = render(COVER, summarise(rows, COVER))
    assert "overall" not in text
    assert "1/4" not in text and "1/3" not in text


def test_a_spec_with_rows_is_scored_by_its_rows() -> None:
    assert summarise([row("bridge", "c", 1.0)], COVER)["greenfield"]["not_green_specs"] == []


def test_every_spec_has_a_form_the_result_schema_knows() -> None:
    schema = json.loads((REPO_ROOT / "metrics/result_schema.json").read_text())
    known = set(schema["properties"]["scenario_form"]["enum"])
    cover = coverage(load_specs())
    assert {d["form"] for d in [*cover["enabled"], *cover["disabled"]]} <= known


def test_voids_are_counted_per_arm_and_comparisons_use_the_intersection() -> None:
    rows = [
        row("bridge", "a", 1.0), row("bridge", "b", None, void=True),
        row("awscdk", "a", 1.0), row("awscdk", "b", 1.0), row("terraconstructs", "b", 1.0),
        row("awscdk", "a", 1.0, form="brownfield"),
    ]
    forms = summarise(rows, COVER)
    assert forms["greenfield"]["void_by_arm"] == {"bridge": 1}
    assert forms["greenfield"]["comparable_specs"] == {
        "awscdk vs bridge": ["a"], "bridge vs terraconstructs": [],
    }
    assert forms["brownfield"]["comparable_specs"]["awscdk vs bridge"] == []
