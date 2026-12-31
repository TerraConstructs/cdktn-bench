#!/usr/bin/env python3
"""What the bridge arm runs, what it does not and why, and its pass rate.

    uv run python metrics/bridge_coverage.py [ROWS_DIR_OR_FILE ...]

Every report that prints a bridge number prints this beside it: an arm measured
only where it works would look better than it is. With result rows it adds, per
scenario form and never pooled across forms:

* the pass rate over the enabled specs, and the same rate with every spec the
  toolchain cannot express or is expected to fail, enabled or not, counted as not
  green (one observation each; a spec with real rows is scored by its rows);
* the specs whose reward proves nothing on this arm (`cannot_grade`): their bridge
  rows enter no rate and no comparison, and each counts as not green;
* the void count per arm, because an unreadable projection voids and a high rate
  would hide failures;
* which specs both arms of each registered comparison have valid rows for: awscdk
  against bridge (the backend) and bridge against terraconstructs (the library).
"""
from __future__ import annotations

import argparse
import json
import sys
from collections import Counter, defaultdict
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(REPO_ROOT), str(REPO_ROOT / "generator")]
import gen  # noqa: E402
from gates.emit_result import derive_scenario_form  # noqa: E402
from spec_model import Spec, load_spec  # noqa: E402

COMPARISONS = (("awscdk", "bridge"), ("bridge", "terraconstructs"))
NOT_GREEN_STATES = ("cannot_express", "expected_to_fail")
UNGRADED_STATE = "cannot_grade"


def load_specs() -> list[Spec]:
    return [load_spec(p) for p in sorted((REPO_ROOT / "specs").glob("*.yaml")) if p.name != "split.yaml"]


def scenario_form(spec: Spec) -> str:
    """The form a bridge row of this spec would carry. No arm changes a spec's
    form, and awscdk's task exists for every spec, a disabled bridge's does not."""
    return derive_scenario_form(gen.task_dir(spec, "awscdk"))


def coverage(specs: list[Spec]) -> dict:
    enabled, disabled = (
        [
            {
                "spec_id": s.id, "form": scenario_form(s), "state": s.arms.bridge.state,
                "reason": " ".join(s.arms.bridge.reason.split()),
            }
            for s in specs if s.arms.bridge.enabled is wanted
        ]
        for wanted in (True, False)
    )
    return {"enabled": enabled, "disabled": disabled}


def by_state(entries: list[dict]) -> str:
    counts = Counter(e["state"] for e in entries if e["state"])
    return "".join(f", {n} {state}" for state, n in sorted(counts.items()))


def load_rows(paths: list[Path]) -> list[dict]:
    files = [f for p in paths for f in (sorted(p.rglob("*.json")) if p.is_dir() else [p])]
    docs = [json.loads(f.read_text()) for f in files]
    flat = [row for doc in docs for row in (doc if isinstance(doc, list) else [doc])]
    return [row for row in flat if isinstance(row, dict) and "arm" in row and "validity_class" in row]


def summarise(rows: list[dict], cover: dict) -> dict:
    decided = [*cover["enabled"], *cover["disabled"]]
    ungraded = {d["spec_id"] for d in decided if d["state"] == UNGRADED_STATE}
    withheld = Counter(
        r.get("scenario_form") or "unknown"
        for r in rows if r["arm"] == "bridge" and r.get("spec_id") in ungraded
    )
    rows = [r for r in rows if r["arm"] != "bridge" or r.get("spec_id") not in ungraded]
    by_form: dict[str, list[dict]] = defaultdict(list)
    for row in rows:
        by_form[row.get("scenario_form") or "unknown"].append(row)
    scored = {r.get("spec_id") for r in rows if r["arm"] == "bridge" and r["validity_class"] == "valid"}
    not_green: dict[str, list[str]] = defaultdict(list)
    for d in decided:
        if d["spec_id"] in ungraded or (d["state"] in NOT_GREEN_STATES and d["spec_id"] not in scored):
            not_green[d["form"]].append(d["spec_id"])
    out = {}
    for form in sorted({*by_form, *not_green, *withheld}):
        group = by_form.get(form, [])
        valid = [r for r in group if r["validity_class"] == "valid"]
        bridge = [r for r in valid if r["arm"] == "bridge"]
        green = sum(r.get("reward") == 1.0 for r in bridge)
        specs_with = lambda arm: {r.get("spec_id") for r in valid if r["arm"] == arm}  # noqa: E731
        out[form] = {
            "bridge_valid": len(bridge),
            "bridge_green": green,
            "not_green_specs": not_green.get(form, []),
            "withheld_rows": withheld[form],
            "void_by_arm": dict(Counter(
                r["arm"] for r in group
                if "verifier voided the trial" in str(r.get("validity_reason") or "")
            )),
            "comparable_specs": {
                f"{a} vs {b}": sorted(specs_with(a) & specs_with(b)) for a, b in COMPARISONS
            },
        }
    return out


def rate(green: int, total: int) -> str:
    return f"{green}/{total}" + (f" ({green / total:.0%})" if total else "")


def render(cover: dict, summary: dict | None) -> str:
    lines = []
    for label in ("enabled", "disabled"):
        lines += [
            f"bridge arm: {len(cover[label])} spec(s) {label}{by_state(cover[label])}",
            *(
                f"  {d['spec_id']}{' [' + d['state'] + ']' if d['state'] else ''}: {d['reason']}"
                for d in cover[label]
            ),
        ]
    if summary is None:
        return "\n".join(lines)
    for form, cell in summary.items():
        extra = cell["not_green_specs"]
        lines += [
            f"{form}:",
            f"  bridge green: {rate(cell['bridge_green'], cell['bridge_valid'])}",
            f"  bridge green, counting {len(extra)} spec(s) without a usable row as not green: "
            + rate(cell["bridge_green"], cell["bridge_valid"] + len(extra))
            + (f" ({', '.join(extra)})" if extra else ""),
            f"  bridge rows withheld ({UNGRADED_STATE}): {cell['withheld_rows']}",
            "  void rows by arm: " + (", ".join(f"{a} {n}" for a, n in sorted(cell["void_by_arm"].items())) or "none"),
            *(f"  comparable specs, {pair}: {', '.join(ids) or 'none'}" for pair, ids in cell["comparable_specs"].items()),
        ]
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n", 1)[0])
    parser.add_argument("rows", nargs="*", type=Path)
    args = parser.parse_args(argv)
    cover = coverage(load_specs())
    print(render(cover, summarise(load_rows(args.rows), cover) if args.rows else None))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
