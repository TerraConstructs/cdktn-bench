"""What the agent spent its turns on: per cell, mean turns, mean context, tool
calls by activity category, the text each category returned, and wall time.

Input is the trial dirs of one or more job runs, joined to result rows by
`trial_id`. Only valid rows are read, and the caller passes one scenario form at
a time, so no figure here mixes forms. A multi-step trial's per-step agent dirs
(`steps/<name>/agent/`) are summed into one trial.

Harness neutrality: a trace reader turns one agent dir into an `AgentTrace` of
neutral `ToolCall` records (tool kind, command or path, result size, seconds),
and categorization reads only those. `READERS` is tried in order: Harbor's ATIF
`agent/trajectory.json` first, then the Claude Code stream transcript for
trials whose trajectory Harbor failed to write
(docs/upstream/harbor-trajectory-step-id-gap.md). A new harness needs its tool
names in metrics/activity_rules.yaml and, only if it writes no ATIF trajectory,
a reader here. Categories and rules: metrics/README.md "Activity breakdown".
"""

from __future__ import annotations

import json
import re
import statistics
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Protocol

import yaml

RULES_PATH = Path(__file__).resolve().parent / "activity_rules.yaml"

KINDS = ("shell", "read", "search", "edit", "other")


@dataclass(frozen=True)
class ToolCall:
    kind: str
    tool: str
    target: str
    result_chars: int
    seconds: float | None = None


@dataclass
class AgentTrace:
    source: str
    turns: int = 0
    context_tokens: list[int] = field(default_factory=list)
    calls: list[ToolCall] = field(default_factory=list)
    wall_seconds: float | None = None


class TraceReader(Protocol):
    name: str

    def read(self, agent_dir: Path, rules: Rules) -> AgentTrace | None:
        """The trace in `agent_dir`, or None when this reader's file is absent."""
        ...


# ---------------------------------------------------------------------------
# Rules
# ---------------------------------------------------------------------------


@dataclass
class Rules:
    categories: list[str]
    harnesses: dict[str, dict[str, Any]]
    library_locations: dict[str, list[str]]
    shell_rules: list[dict[str, Any]]
    kind_rules: dict[str, str]

    def harness(self, name: str | None) -> dict[str, Any]:
        return self.harnesses.get(name or "", {"tools": {}, "command_keys": [], "path_keys": []})

    def library_regex(self, arm: str) -> re.Pattern[str]:
        pats = list(self.library_locations.get("all", [])) + list(self.library_locations.get(arm, []))
        return re.compile("|".join(f"(?:{p})" for p in pats)) if pats else re.compile(r"(?!x)x")


def load_rules(path: Path = RULES_PATH) -> Rules:
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    rules = Rules(
        categories=list(data["categories"]),
        harnesses=data["harnesses"],
        library_locations=data["library_locations"],
        shell_rules=data["shell_rules"],
        kind_rules=data["kind_rules"],
    )
    named = {r["category"] for r in rules.shell_rules} | set(rules.kind_rules.values())
    unknown = sorted(named - set(rules.categories))
    if unknown:
        raise ValueError(f"{path}: rules name categories outside `categories`: {unknown}")
    for h, block in rules.harnesses.items():
        bad = sorted(set(block.get("tools", {}).values()) - set(KINDS))
        if bad:
            raise ValueError(f"{path}: harness {h} maps tools to unknown kinds {bad}")
    for r in rules.shell_rules:
        if "pattern" in r:
            re.compile(r["pattern"])
    return rules


def categorize(call: ToolCall, arm: str, rules: Rules) -> str:
    library = rules.library_regex(arm)
    if call.kind == "shell":
        for rule in rules.shell_rules:
            if rule.get("library"):
                hit = library.search(call.target)
            else:
                hit = re.search(rule["pattern"], call.target, re.MULTILINE)
            if hit:
                return rule["category"]
        return "other-shell"
    if call.kind in ("read", "search") and library.search(call.target):
        return "lib-read"
    return rules.kind_rules.get(call.kind, "other-tool")


def _neutral_call(name: str, args: Any, harness: dict[str, Any]) -> tuple[str, str]:
    kind = harness.get("tools", {}).get(name, "other")
    args = args if isinstance(args, dict) else {}
    keys = harness.get("command_keys", []) if kind == "shell" else harness.get("path_keys", [])
    if kind == "search":
        target = json.dumps(args, sort_keys=True)
    else:
        target = next((str(args[k]) for k in keys if args.get(k)), "")
    return kind, target


def _content_chars(content: Any) -> int:
    if content is None:
        return 0
    if isinstance(content, str):
        return len(content)
    if isinstance(content, list):
        return sum(
            len(c.get("text", "")) if isinstance(c, dict) else _content_chars(c) for c in content
        )
    if isinstance(content, dict) and "text" in content:
        return len(content["text"])
    return len(json.dumps(content))


def _ts(value: Any) -> datetime | None:
    if not isinstance(value, str) or not value:
        return None
    try:
        return datetime.fromisoformat(value)
    except ValueError:
        return None


def _span(stamps: Iterable[datetime | None]) -> float | None:
    seen = [s for s in stamps if s is not None]
    return (max(seen) - min(seen)).total_seconds() if seen else None


# ---------------------------------------------------------------------------
# Readers
# ---------------------------------------------------------------------------


def _atif_model_results(step: dict[str, Any]) -> dict[str, Any]:
    """Result content by call id, as the model received it. Harbor's converter
    appends echoes and metadata to `observation.results[].content` (a shell
    result twice, a file read with its structured copy, an edit with the
    patch), and keeps the unmodified result under
    `extra.tool_result_metadata.raw_tool_result`; that one wins when present."""
    results = {
        r.get("source_call_id"): r.get("content")
        for r in ((step.get("observation") or {}).get("results") or [])
    }
    raw = ((step.get("extra") or {}).get("tool_result_metadata") or {}).get("raw_tool_result")
    if isinstance(raw, dict) and raw.get("tool_use_id") in results:
        results[raw["tool_use_id"]] = raw.get("content")
    return results


class AtifReader:
    """Harbor's agent-neutral ATIF trajectory. A turn is a step carrying
    `metrics` (one LLM call); its context is `prompt_tokens`, which includes
    cache reads. ATIF stamps no result time, so a call's seconds run to the next
    step's timestamp and include the next turn's model latency."""

    name = "atif"

    def read(self, agent_dir: Path, rules: Rules) -> AgentTrace | None:
        path = agent_dir / "trajectory.json"
        if not path.is_file():
            return None
        traj = json.loads(path.read_text(encoding="utf-8"))
        harness = rules.harness((traj.get("agent") or {}).get("name"))
        steps = traj.get("steps") or []
        stamps = [_ts(s.get("timestamp")) for s in steps]
        trace = AgentTrace(source=self.name, wall_seconds=_span(stamps))
        for i, step in enumerate(steps):
            metrics = step.get("metrics")
            if step.get("source") == "agent" and metrics:
                trace.turns += 1
                trace.context_tokens.append(int(metrics.get("prompt_tokens") or 0))
            results = _atif_model_results(step)
            nxt = next((s for s in stamps[i + 1:] if s is not None), None)
            secs = (nxt - stamps[i]).total_seconds() if nxt and stamps[i] else None
            for tc in step.get("tool_calls") or []:
                kind, target = _neutral_call(tc.get("function_name", ""), tc.get("arguments"), harness)
                trace.calls.append(
                    ToolCall(
                        kind=kind,
                        tool=tc.get("function_name", ""),
                        target=target,
                        result_chars=_content_chars(results.get(tc.get("tool_call_id"))),
                        seconds=secs,
                    )
                )
        return trace


class ClaudeCodeStreamReader:
    """Claude Code's `--output-format stream-json` transcript. One assistant
    message arrives as several events sharing `message.id`; it is one turn, and
    its usage is read once. A call's seconds run from its tool_use event to its
    tool_result event."""

    name = "claude-code-stream"
    harness_name = "claude-code"

    def read(self, agent_dir: Path, rules: Rules) -> AgentTrace | None:
        path = agent_dir / "claude-code.txt"
        if not path.is_file():
            return None
        harness = rules.harness(self.harness_name)
        trace = AgentTrace(source=self.name)
        seen: set[str] = set()
        pending: dict[str, tuple[str, str, str, datetime | None]] = {}
        stamps: list[datetime | None] = []
        for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
            try:
                event = json.loads(line)
            except ValueError:
                continue
            if not isinstance(event, dict):
                continue
            ts = _ts(event.get("timestamp") or event.get("written_at"))
            stamps.append(ts)
            message = event.get("message") or {}
            if event.get("type") == "assistant":
                mid = message.get("id")
                if mid and mid not in seen:
                    seen.add(mid)
                    usage = message.get("usage") or {}
                    trace.turns += 1
                    trace.context_tokens.append(
                        int(usage.get("input_tokens") or 0)
                        + int(usage.get("cache_read_input_tokens") or 0)
                        + int(usage.get("cache_creation_input_tokens") or 0)
                    )
                for block in message.get("content") or []:
                    if isinstance(block, dict) and block.get("type") == "tool_use":
                        kind, target = _neutral_call(block.get("name", ""), block.get("input"), harness)
                        pending[block.get("id", "")] = (kind, block.get("name", ""), target, ts)
            elif event.get("type") == "user" and isinstance(message.get("content"), list):
                for block in message["content"]:
                    if not (isinstance(block, dict) and block.get("type") == "tool_result"):
                        continue
                    kind, tool, target, t0 = pending.pop(
                        block.get("tool_use_id", ""), ("other", "", "", None)
                    )
                    trace.calls.append(
                        ToolCall(
                            kind=kind,
                            tool=tool,
                            target=target,
                            result_chars=_content_chars(block.get("content")),
                            seconds=(ts - t0).total_seconds() if ts and t0 else None,
                        )
                    )
        for kind, tool, target, _ in pending.values():
            trace.calls.append(ToolCall(kind=kind, tool=tool, target=target, result_chars=0))
        trace.wall_seconds = _span(stamps)
        return trace


READERS: tuple[TraceReader, ...] = (AtifReader(), ClaudeCodeStreamReader())


def agent_dirs(trial_dir: Path) -> list[Path]:
    """`agent/` for a single-step trial, else every `steps/<name>/agent/` in order."""
    if (trial_dir / "agent").is_dir():
        return [trial_dir / "agent"]
    return sorted(p for p in (trial_dir / "steps").glob("*/agent") if p.is_dir())


def read_trial(trial_dir: Path, rules: Rules, readers: Iterable[TraceReader] = READERS) -> AgentTrace | None:
    """One trace for the whole trial, steps summed; None when any agent dir has
    no readable trace, since a partial sum would undercount the trial."""
    readers = tuple(readers)
    parts: list[AgentTrace] = []
    for adir in agent_dirs(trial_dir):
        trace = next((t for t in (r.read(adir, rules) for r in readers) if t is not None), None)
        if trace is None:
            return None
        parts.append(trace)
    if not parts:
        return None
    sources = sorted({p.source for p in parts})
    walls = [p.wall_seconds for p in parts if p.wall_seconds is not None]
    return AgentTrace(
        source="+".join(sources),
        turns=sum(p.turns for p in parts),
        context_tokens=[c for p in parts for c in p.context_tokens],
        calls=[c for p in parts for c in p.calls],
        wall_seconds=sum(walls) if walls else None,
    )


# ---------------------------------------------------------------------------
# Trial index and aggregation
# ---------------------------------------------------------------------------


def index_trials(jobs_dirs: Iterable[Path]) -> dict[str, Path]:
    """trial_id -> trial dir, for every dir holding a `config.json` at depth
    1-3 under each jobs dir (a run dir, a job dir, or a dir of jobs)."""
    index: dict[str, Path] = {}
    for root in jobs_dirs:
        root = Path(root)
        if not root.is_dir():
            raise FileNotFoundError(f"--jobs-dir {root}: not a directory")
        for depth in ("*", "*/*", "*/*/*"):
            for cfg in root.glob(f"{depth}/config.json"):
                trial = cfg.parent
                if not ((trial / "agent").is_dir() or (trial / "steps").is_dir()):
                    continue
                prior = index.get(trial.name)
                if prior is not None and prior.resolve() != trial.resolve():
                    raise ValueError(f"trial id {trial.name} found twice: {prior} and {trial}")
                index[trial.name] = trial
    return index


def _mean(values: list[float]) -> float | None:
    return statistics.fmean(values) if values else None


def summarize_traces(traces: list[AgentTrace], arm: str, rules: Rules) -> dict[str, Any]:
    cats = rules.categories
    calls = {c: [] for c in cats}
    chars = {c: [] for c in cats}
    secs = {c: [] for c in cats}
    for t in traces:
        n = dict.fromkeys(cats, 0)
        ch = dict.fromkeys(cats, 0)
        s = dict.fromkeys(cats, 0.0)
        for call in t.calls:
            cat = categorize(call, arm, rules)
            n[cat] += 1
            ch[cat] += call.result_chars
            s[cat] += call.seconds or 0.0
        for c in cats:
            calls[c].append(n[c])
            chars[c].append(ch[c])
            secs[c].append(s[c])
    return {
        "mean_turns": _mean([t.turns for t in traces]),
        "mean_context_tokens": _mean(
            [statistics.fmean(t.context_tokens) for t in traces if t.context_tokens]
        ),
        "mean_wall_seconds": _mean([t.wall_seconds for t in traces if t.wall_seconds is not None]),
        "mean_calls": {c: _mean(calls[c]) for c in cats},
        "mean_result_chars": {c: _mean(chars[c]) for c in cats},
        "mean_seconds": {c: _mean(secs[c]) for c in cats},
    }


def _cell(row: dict[str, Any]) -> tuple[str, str, str, str]:
    # Imported here because metrics.tokens_to_green imports this module.
    from metrics.tokens_to_green import row_model

    return row["arm"], row_model(row), row["harness"], row.get("effort") or "default"


def build_activity_breakdown(
    rows: list[dict[str, Any]],
    trial_index: dict[str, Path],
    rules: Rules | None = None,
    readers: Iterable[TraceReader] = READERS,
) -> dict[str, Any]:
    """Per (arm, model, harness, effort) cell of ONE scenario form's rows."""
    forms = {r.get("scenario_form") for r in rows}
    if len(forms) > 1:
        raise ValueError(f"build_activity_breakdown: rows span scenario forms {sorted(map(str, forms))}")
    rules = rules or load_rules()
    readers = tuple(readers)
    groups: dict[tuple[str, str, str, str], list[dict[str, Any]]] = {}
    for row in rows:
        if row.get("validity_class") == "valid":
            groups.setdefault(_cell(row), []).append(row)
    cells = []
    for key in sorted(groups):
        traces: list[AgentTrace] = []
        sources: dict[str, int] = {}
        no_trial_dir = no_trace = 0
        for row in groups[key]:
            trial = trial_index.get(row.get("trial_id") or "")
            if trial is None:
                no_trial_dir += 1
                continue
            trace = read_trial(trial, rules, readers)
            if trace is None:
                no_trace += 1
                continue
            traces.append(trace)
            sources[trace.source] = sources.get(trace.source, 0) + 1
        arm, model, harness, effort = key
        cells.append(
            {
                "arm": arm,
                "model": model,
                "harness": harness,
                "effort": effort,
                "n_valid": len(groups[key]),
                "n_traced": len(traces),
                "n_no_trial_dir": no_trial_dir,
                "n_no_trace": no_trace,
                "sources": dict(sorted(sources.items())),
                **summarize_traces(traces, arm, rules),
            }
        )
    return {"categories": rules.categories, "cells": cells}


# ---------------------------------------------------------------------------
# Markdown
# ---------------------------------------------------------------------------


def _f(value: float | None, scale: float = 1.0, digits: int = 1) -> str:
    return "n/a" if value is None else f"{value / scale:.{digits}f}"


def render_activity_breakdown(lines: list[str], form: str, block: dict[str, Any]) -> None:
    cats = block["categories"]
    lines.append(f"### Activity breakdown ({form}, valid trials, means per trial)")
    lines.append("")
    lines.append(
        "Tool calls sorted by metrics/activity_rules.yaml; a multi-step trial sums its "
        "steps. Context is the prompt tokens of a turn, cache reads included. "
        "`lib-read` text is the characters library reads returned to the agent."
    )
    lines.append("")
    lines.append(
        "| Arm | Model | Harness | Effort | Traced/valid | Turns | Context (k tok) | "
        + " | ".join(f"{c} calls" for c in cats)
        + " | lib-read text (k chars) | Wall (s) | Source |"
    )
    lines.append("|" + "---|" * (10 + len(cats)))
    for c in block["cells"]:
        lines.append(
            f"| {c['arm']} | {c['model']} | {c['harness']} | {c['effort']} | "
            f"{c['n_traced']}/{c['n_valid']} | {_f(c['mean_turns'])} | "
            f"{_f(c['mean_context_tokens'], 1000)} | "
            + " | ".join(_f(c["mean_calls"][k]) for k in cats)
            + f" | {_f(c['mean_result_chars']['lib-read'], 1000)} | "
            f"{_f(c['mean_wall_seconds'], digits=0)} | "
            + ", ".join(f"{k} {v}" for k, v in c["sources"].items())
            + " |"
        )
    lines.append("")
    lines.append(
        "Result text (k chars) and seconds per category; seconds run from the call to "
        "the agent's next step."
    )
    lines.append("")
    lines.append("| Arm | Model | Harness | Effort | " + " | ".join(cats) + " |")
    lines.append("|" + "---|" * (4 + len(cats)))
    for c in block["cells"]:
        lines.append(
            f"| {c['arm']} | {c['model']} | {c['harness']} | {c['effort']} | "
            + " | ".join(
                f"{_f(c['mean_result_chars'][k], 1000)} / {_f(c['mean_seconds'][k], digits=0)}s"
                for k in cats
            )
            + " |"
        )
