"""scripts/cloud/battery_status.py: per-task outcomes, exception counts, void
causes listed, multi-step cost summed over steps, unfinished trials fail."""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path

_SPEC = importlib.util.spec_from_file_location(
    "battery_status", Path(__file__).resolve().parent.parent / "scripts" / "cloud" / "battery_status.py"
)
battery_status = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(battery_status)


def trial(run: Path, name: str, task: str, result: dict | None) -> None:
    d = run / name
    d.mkdir(parents=True)
    (d / "config.json").write_text(json.dumps({"task": {"path": f"tasks/anchor/{task}"}}))
    if result is not None:
        (d / "result.json").write_text(json.dumps(result))


def test_summary(tmp_path: Path, capsys) -> None:
    run = tmp_path / "run"
    ok = {"verifier_result": {"rewards": {"reward": 1.0}}, "agent_result": {"cost_usd": 0.5}}
    contaminated = {
        "verifier_result": None,
        "agent_result": None,
        "exception_info": {"exception_type": "AccountContaminatedError", "exception_message": "acct\nflag"},
    }
    multi = {
        "verifier_result": {"rewards": {"reward": 0.0}},
        "agent_result": None,
        "step_results": [{"agent_result": {"cost_usd": 0.25}}, {"agent_result": {"cost_usd": 0.25}}],
    }
    trial(run, "a__1", "s-hcl-raw", ok)
    trial(run, "a__2", "s-hcl-raw", contaminated)
    trial(run, "b__1", "m-awscdk", multi)
    (run / "result.json").write_text("{}")

    s = battery_status.summarize([run])
    assert s["n_trials"] == 3 and s["n_unfinished"] == 0
    assert s["cost_usd"] == 1.0
    assert s["exceptions"] == {"AccountContaminatedError": 1}
    assert [v["type"] for v in s["voids"]] == ["AccountContaminatedError"]
    assert s["voids"][0]["message"] == "acct flag"
    assert s["per_task"]["s-hcl-raw"] == {"AccountContaminatedError": 1, "reward=1.0": 1, "reward=None": 1}
    assert battery_status.main([str(run)]) == 0

    trial(run, "c__1", "s-hcl-raw", None)
    assert battery_status.main([str(run)]) == 1
    assert "UNFINISHED" in capsys.readouterr().out
