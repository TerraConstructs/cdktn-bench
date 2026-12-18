#!/usr/bin/env python3
"""Summarize a finished job run from its trial dirs' `result.json`: one line
per task (trials, rewards, exceptions), exception counts by type, every trial
whose exception names a void cause, and the agent cost.

    python3 scripts/cloud/battery_status.py <run-dir>... [--void-cause NAME ...]

Standard library only, so it runs on the run host before anything is copied
back. A trial dir without `result.json` is counted as unfinished. Exit 1 when
any trial is unfinished.
"""

from __future__ import annotations

import argparse
import collections
import json
import sys
from pathlib import Path
from typing import Any

# Exception types that void a trial for an environment reason, not the agent's.
VOID_CAUSES = ("ResetFailedError", "AccountContaminatedError")


def _reward(result: dict[str, Any]) -> float | None:
    rewards = (result.get("verifier_result") or {}).get("rewards") or {}
    return rewards.get("reward") if isinstance(rewards, dict) else None


def _cost(result: dict[str, Any]) -> float:
    top = (result.get("agent_result") or {}).get("cost_usd")
    if top is not None:
        return float(top)
    return sum(
        float((s.get("agent_result") or {}).get("cost_usd") or 0)
        for s in result.get("step_results") or []
    )


def _exception(result: dict[str, Any]) -> tuple[str | None, str]:
    info = result.get("exception_info") or {}
    for step in result.get("step_results") or []:
        info = info or (step.get("exception_info") or {})
    message = (info.get("exception_message") or "").replace("\n", " ")
    return info.get("exception_type"), message


def _task(trial: Path) -> str:
    try:
        return Path(json.loads((trial / "config.json").read_text())["task"]["path"]).name
    except (OSError, ValueError, KeyError, TypeError):
        return trial.name.split("__")[0]


def summarize(run_dirs: list[Path], void_causes: tuple[str, ...] = VOID_CAUSES) -> dict[str, Any]:
    per_task: dict[str, collections.Counter] = collections.defaultdict(collections.Counter)
    exceptions: collections.Counter = collections.Counter()
    voids: list[dict[str, str]] = []
    unfinished: list[str] = []
    cost = 0.0
    n_trials = 0
    for run in run_dirs:
        for trial in sorted(p for p in run.iterdir() if p.is_dir() and (p / "config.json").is_file()):
            n_trials += 1
            task = _task(trial)
            path = trial / "result.json"
            if not path.is_file():
                unfinished.append(str(trial))
                per_task[task]["unfinished"] += 1
                continue
            result = json.loads(path.read_text())
            cost += _cost(result)
            per_task[task][f"reward={_reward(result)}"] += 1
            exc, message = _exception(result)
            if exc:
                exceptions[exc] += 1
                per_task[task][exc] += 1
                if exc in void_causes:
                    voids.append({"trial": str(trial), "type": exc, "message": message[:200]})
    return {
        "n_trials": n_trials,
        "n_unfinished": len(unfinished),
        "unfinished": unfinished,
        "exceptions": dict(exceptions.most_common()),
        "voids": voids,
        "cost_usd": cost,
        "per_task": {t: dict(sorted(c.items())) for t, c in sorted(per_task.items())},
    }


def render(summary: dict[str, Any]) -> str:
    lines = [f"{'task':60s} outcomes"]
    for task, counts in summary["per_task"].items():
        lines.append(f"{task:60s} " + ", ".join(f"{k}:{v}" for k, v in counts.items()))
    lines.append("")
    lines.append(
        f"trials: {summary['n_trials']}  unfinished: {summary['n_unfinished']}  "
        f"agent cost: ${summary['cost_usd']:.2f}"
    )
    lines.append("exceptions: " + (", ".join(f"{k}={v}" for k, v in summary["exceptions"].items()) or "none"))
    for v in summary["voids"]:
        lines.append(f"VOID {v['type']} {v['trial']} | {v['message']}")
    for u in summary["unfinished"]:
        lines.append(f"UNFINISHED {u}")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("run_dirs", type=Path, nargs="+")
    parser.add_argument("--void-cause", action="append", default=None)
    parser.add_argument("--json", action="store_true", help="Print the summary as JSON.")
    args = parser.parse_args(argv)
    causes = tuple(args.void_cause) if args.void_cause else VOID_CAUSES
    summary = summarize(args.run_dirs, causes)
    print(json.dumps(summary, indent=2) if args.json else render(summary))
    return 1 if summary["n_unfinished"] else 0


if __name__ == "__main__":
    sys.exit(main())
