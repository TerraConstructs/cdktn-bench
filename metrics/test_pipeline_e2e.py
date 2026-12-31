"""metrics/test_pipeline_e2e.py — end-to-end proof that gates/emit_result.py's
output and metrics/tokens_to_green.py's input actually agree in practice.

Fixes the "the headline metric script is orphaned from the run pipeline"
finding (2026-08-06): no make target invoked metrics/tokens_to_green.py at
all, scripts/run-bench.sh never called it post-run, and `make ci`/`make
check` only ever exercised it against synthetic rows hand-built inside its
own test module -- nothing in the repo produced a directory of real
gate-emitted result rows and fed it through the aggregator, so a format
drift between gates/emit_result.py::to_result_row's output and
metrics/tokens_to_green.py's input (or metrics/result_schema.json itself)
could land and stay invisible.

This module: runs Gate 2+3 (gates.emit_result.build_result_record +
to_result_row) against the real gates/tests fixtures via
metrics/emit_fixture_rows.py's own generate_rows() (the same rows
`check-result-schema` already validates against the schema), writes them
to a temp directory in the same shape a real job's output would be (one
JSON file per row), runs the REAL tokens_to_green.main() CLI entry point
over that directory, and asserts the resulting benchmark.json has the
shape a real downstream consumer depends on. Wired into `make check` via
mk/metrics.mk's `check-metrics-e2e`.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

_REPO_ROOT = Path(__file__).resolve().parent.parent
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from metrics.emit_fixture_rows import generate_rows  # noqa: E402
from metrics.tokens_to_green import main  # noqa: E402


def _write_rows_as_a_real_job_would(tmp_path: Path) -> int:
    """One JSON file per row, mirroring a real job's per-trial output
    layout (docs/aws-bench-guide.md §6) -- not one big array file, so this
    also exercises find_row_files()'s recursive directory walk for real."""
    rows = generate_rows()
    for label, row in rows:
        safe_name = label.replace("/", "-")
        (tmp_path / f"{safe_name}.json").write_text(json.dumps(row))
    return len(rows)


def test_gate_emitted_rows_flow_end_to_end_through_tokens_to_green(tmp_path: Path) -> None:
    n_rows = _write_rows_as_a_real_job_would(tmp_path)
    assert n_rows > 0, "metrics/emit_fixture_rows.py::generate_rows() produced nothing to test against"

    rc = main([str(tmp_path)])
    assert rc == 0, "tokens_to_green.main() rejected a real gates/emit_result.py-shaped row"

    out_json_path = tmp_path / "benchmark.json"
    out_md_path = tmp_path / "benchmark.md"
    assert out_json_path.exists()
    assert out_md_path.exists()

    report = json.loads(out_json_path.read_text())
    assert report["n_rows_loaded"] == n_rows
    assert report["n_rows_rejected"] == 0
    assert report["load_errors"] == []

    # Shape a real downstream consumer depends on -- not just "the file
    # exists", but that the keys this pipeline's own review findings
    # added (split stratification, per-scenario breakdown,
    # tier1_not_verifiable accounting) actually round-trip from a real
    # gate-emitted row, not just a hand-authored test fixture.
    for key in ("cells", "headline_cells", "train_cells", "split_composition", "tier_attribution"):
        assert key in report, f"benchmark.json is missing expected top-level key {key!r}"

    # Every top-level block is a single form's numbers, so it exists only
    # while the fixture rows are all one form; assert that before indexing it.
    assert report["pooling_refused"] is False
    assert report["scenario_forms"] == ["greenfield"]
    assert len(report["cells"]) >= 1
    cell = report["cells"][0]
    for key in (
        "n_valid",
        "n_tier1_not_verifiable",
        "output_tokens_to_green_km",
        "input_uncached_tokens_to_green_km",
        "input_cached_tokens_to_green_km",
        "cost_to_green_km_usd",
        "n_missing_cost",
        "tokens_to_green_km",
        "tokens_to_green_km_own_stopping_point",
        "scenario_coverage",
        "by_scenario",
        "n_iterations_unknown",
    ):
        assert key in cell, f"cell is missing expected key {key!r}"

    # metrics/emit_fixture_rows.py's fixture rows carry no real spec.id
    # (spec_id=None -> "unclassified" -- see that module's own comment),
    # so they must land in split_composition's unclassified bucket, not
    # silently vanish or get miscounted into headline_cells/train_cells.
    assert report["split_composition"]["n_unclassified_rows"] == n_rows
    assert report["headline_cells"] == []
    assert report["train_cells"] == []

    md = out_md_path.read_text()
    assert "HEADLINE" in md


def test_the_labelled_cost_measures_reach_benchmark_json_and_markdown(tmp_path: Path) -> None:
    """Output tokens (the headline), uncached input, cache-read input and USD
    cost to green arrive from gate-emitted rows, each over its own field, and
    the row total is input + output with the cache reads counted once."""
    rows = dict(generate_rows())
    for row in rows.values():
        assert row["tokens_total"] == row["tokens_input"] + row["tokens_output"]
    _write_rows_as_a_real_job_would(tmp_path)
    assert main([str(tmp_path)]) == 0

    report = json.loads((tmp_path / "benchmark.json").read_text())
    assert report["headline_convention"]["headline"] == "output_tokens_to_green_km"
    cells = {c["arm"]: c for c in report["cells"]}
    genuine = rows["awscdk/genuine"]
    cell = cells["awscdk"]
    assert cell["output_tokens_to_green_km"]["median"] == genuine["tokens_output"]
    assert cell["input_uncached_tokens_to_green_km"]["median"] == (
        genuine["tokens_input"] - genuine["tokens_cached"]
    )
    assert cell["input_cached_tokens_to_green_km"]["median"] == genuine["tokens_cached"]
    assert cell["cost_to_green_km_usd"]["median"] == genuine["cost_usd"]
    assert cell["n_missing_cost"] == 0
    assert cell["tokens_to_green_km"]["median"] == genuine["tokens_input"] + genuine["tokens_output"]

    md = (tmp_path / "benchmark.md").read_text()
    assert "**Output tokens to green** median" in md
    assert "Cost to green (USD)" in md


def test_a_mixed_form_directory_refuses_a_combined_headline_end_to_end(tmp_path: Path) -> None:
    """The refusal, proved through the real CLI rather than over hand-built
    rows: two forms in one directory means one section per form, no top-level
    headline anyone can read, and no way to average them together."""
    rows = generate_rows()
    assert rows, "generate_rows() produced nothing to test against"
    for i, (label, row) in enumerate(rows):
        row = dict(row)
        row["scenario_form"] = "brownfield" if i % 2 else "greenfield"
        (tmp_path / f"{label.replace('/', '-')}.json").write_text(json.dumps(row))

    assert main([str(tmp_path)]) == 0

    report = json.loads((tmp_path / "benchmark.json").read_text())
    assert report["pooling_refused"] is True
    assert report["scenario_forms"] == ["greenfield", "brownfield"]
    for key in ("cells", "headline_cells", "train_cells", "split_composition", "tier_attribution"):
        assert report[key] is None, f"{key} must be null when forms are not pooled"
    for form in report["scenario_forms"]:
        assert report["by_scenario_form"][form]["n_rows"] > 0

    md = (tmp_path / "benchmark.md").read_text()
    assert md.count("## Scenario form:") == 2
    assert "## Scenario form: greenfield" in md
    assert "## Scenario form: brownfield" in md


def test_the_profile_columns_reach_benchmark_json_and_the_markdown(tmp_path: Path) -> None:
    """ROADMAP M1: rbw, escape-hatch and blast radius are first-class row fields,
    so they must arrive in the report without a second pass over the job dir."""
    _write_rows_as_a_real_job_would(tmp_path)
    assert main([str(tmp_path)]) == 0

    report = json.loads((tmp_path / "benchmark.json").read_text())
    profiles = {c["arm"]: c["profile"] for c in report["cells"]}
    assert set(profiles) == {"awscdk", "hcl-raw", "terraconstructs", "hcl-modules", "bridge"}

    for arm, profile in profiles.items():
        # One valid fixture per arm carries a transcript; its two invalid
        # siblings are excluded from the cell before the profile is computed.
        assert profile["n_rbw_known"] == 1, arm
        assert profile["rbw_pct"]["mean"] == 90.0, arm
        assert profile["n_blast_radius_unknown"] == 0, arm

    # A template-sourced row is summarized under its own source, never pooled
    # with plan rows: it has no action breakdown to average.
    assert list(profiles["awscdk"]["blast_radius_by_source"]) == ["cloudformation-template"]
    assert profiles["awscdk"]["blast_radius_by_source"]["cloudformation-template"]["replaced"] is None
    assert profiles["awscdk"]["escape_hatch"]["yes"] == 1

    # The bridge arm is graded on a template but deploys a plan, which is what counts.
    assert list(profiles["bridge"]["blast_radius_by_source"]) == ["terraform-plan"]

    plan_block = profiles["hcl-modules"]["blast_radius_by_source"]["terraform-plan"]
    assert plan_block["replaced"]["mean"] == 1.0
    assert plan_block["module_scoped"]["mean"] == 2.0
    # hcl-raw has no abstraction to leave: "n/a", counted apart from "no".
    assert profiles["hcl-raw"]["escape_hatch"] == {
        "yes": 0, "no": 0, "not_applicable": 1, "n_unknown": 0
    }

    md = (tmp_path / "benchmark.md").read_text()
    assert "rbw% mean (n)" in md
    assert "Escape hatch y/n/na (unk)" in md
    assert "Blast radius mean per source" in md
    assert "terraform-plan: 6.0 res, 1.0 repl (n=1)" in md
