"""gates/audit.py — Gate 2 of the three-gate integrity pattern.

"Did the trial actually run the arm's toolchain, or did the agent bypass it
and grep/cat its way to a green trial?" — the finding this gate exists to
catch is lex00's own: CDK 2/24 and Alchemy 0/24 trials ever invoked their
arm's own tool (``docs/lex00-bench-diff.md`` §2.2). A green reward with no
toolchain evidence is not a scored result, it's an invalid-bypass.

Reads Harbor's ATIF ``trajectory.json`` (``<job_dir>/<trial_name>/agent/trajectory.json``
per RECON.md §3) — or, for a step Harbor's own converter rejected and left
without one, the ``agent/claude-code.txt`` stream transcript beside it
(``steps_from_claude_code_stream``, ``docs/gates.md``) — and walks
``steps[].tool_calls[]`` for Bash invocations
(``function_name == "Bash"``, ``arguments.command``). Matching is
**positional, not textual**: each ``&&``/``||``/``;``/``|``/newline-delimited
segment of the command is shell-tokenized (``shlex``, with ``#``-comments
stripped first), a leading ``(``/``then``/``do``/``else`` shell-syntax token
and a trailing subshell ``)`` are stripped (so ``(cd app && cdk synth)`` and
``if ...; then cdk synth; fi`` still expose the real argv[0]), any leading
wrapper the segment is invoked through (env-var assignments, ``sudo``,
``env``, ``timeout``/``nice``/``ionice``/``stdbuf`` [+ their numeric/flag
args], ``npx [flags]``, ``pnpm|yarn|npm exec|dlx|run``) is peeled off, and
the arm's tool is credited ONLY if it is the resulting argv[0] (by
basename) — with the required subcommand (``synth``/``validate``/``plan``)
present as one of the later argv tokens. A versioned npx/dlx package
argument (``npx aws-cdk@2 synth``) is resolved through
``_resolve_npm_package_token`` to the CLI binary name it actually execs
(``aws-cdk`` → ``cdk``) before the argv[0] comparison. A segment whose
resolved argv[0] is a shell itself (``bash``/``sh``/``zsh``/``ksh``/``dash``)
invoked as ``... -c '<command string>'`` is recursed into: the quoted
argument is re-segmented and matched the same way, so ``bash -c 'cdk
synth'`` is credited exactly like a direct invocation. A bare mention of
"terraform" or "cdk synth" as an *argument* to
``echo``/``printf``/``grep``/``cat``/``which``/``man``/... never satisfies
this, because those tools occupy argv[0] instead and the check fails on
argv[0] alone — no separate denylist is needed. A ``#``-comment line, or the
same words spelled inside a quoted string handed to ``echo``, both tokenize
to a non-matching (or empty) argv[0] for the same reason.

Positive-evidence matching, not exit-code sniffing on its own — we don't
require the underlying command to have exited 0 (a failed ``cdk synth``
still proves the agent *tried* the real toolchain, which is the question
this gate answers; whether it ultimately succeeded is the reward's job).
However, a positionally-matched call whose ``observation`` shows the tool
was never actually available to run — "command not found"/exit 127, or
SIGKILLed/exit 137 — is evidence of a *degraded arm*, not of the agent
choosing to bypass a working toolchain, so it is tracked separately (see
``status``/``degraded`` below) rather than silently counted as valid.

Structured exit codes, when available, are trusted over free-text
classification. Harbor's ``claude_code.py``'s ``_format_tool_result``
records the Bash tool's real exit code on the matching STEP's
``extra.metadata.tool_use_result`` (``exitCode``/``exit_code``) — see
``_extract_structured_exit_code``. When that signal is present and
unambiguous (the step carries exactly one tool call, so there's no question
which call it belongs to), it alone decides ``ok``/``failed``/``missing``/
``sigkill``, and no agent-authored observation text can override it — an
agent printing a forged ``bash: cdk: command not found`` after a real,
successful, exit-0 run no longer routes the trial to invalid-infra.
**Residual channel**: when no structured signal is available — a different
harness/producer, a step whose ``extra`` covers more than one tool call, or
a trajectory captured before this field existed — classification still
falls back to the anchored free-text heuristics below (see
``_classify_evidence_status``), and an agent can in principle still
self-void its own trial there by printing an anchored fake status line as
the first/last line of otherwise-suppressed real output. Anchoring bounds
this (see ``_tool_missing_pattern``/``_EXIT_CODE_LINE_RE``) but does not
eliminate it; closing it fully would require every trajectory producer to
supply a structured exit code.
"""

from __future__ import annotations

import argparse
import json
import posixpath
import re
import shlex
import sys
from collections.abc import Iterable
from pathlib import Path
from typing import Any

# Per-arm evidence: (pattern_name, required argv[0] basename, required subcommands
# or None). A segment counts iff its argv[0], after `_peel_wrappers`, equals the
# required name and, when subcommands are given, one of them is a later token.
# Whole-word equality keeps `cdktn synth` from satisfying awscdk's `cdk synth`.
Pattern = tuple[str, str, frozenset[str] | None]

# argv[0] stand-ins, so neither an npm script nor an app entry can be mistaken
# for a binary of the same name (`_peel_wrappers`, `_app_entry_token`).
_NPM_SCRIPT_PREFIX = "npm-run:"
_APP_ENTRY_PREFIX = "app-entry:"

# Every arm image's WORKDIR: an absolute path to the app entry is under it.
_WORKSPACE_DIR = "/app/project/"


def _cdk_shaped(*, cli: str, app_entry: str, scripts: tuple[str, ...]) -> list[Pattern]:
    """The one evidence rule of every CDK-shaped arm: the arm's program was
    compiled or synthesized by the arm's own toolchain.

    The arguments are the arm's own files and nothing else: ``cli`` its CLI's
    binary, ``app_entry`` the script its cdk.json/cdktf.json ``app`` command hands
    to node, ``scripts`` the compile and synth scripts of its package.json.
    ``gates/tests/test_audit.py`` compares them with those files.
    """
    return [
        ("tsc", "tsc", None),
        (f"{cli} synth", cli, frozenset({"synth", "deploy", "diff"})),
        (f"node {app_entry}", _APP_ENTRY_PREFIX + app_entry, None),
        *((f"npm run {script}", _NPM_SCRIPT_PREFIX + script, None) for script in scripts),
    ]


# `terraform fmt` and `terraform init` read no resource against a provider schema,
# so neither is evidence. Both HCL arms run the same binary and share the rule.
_HCL_PATTERNS: list[Pattern] = [
    ("terraform validate", "terraform", frozenset({"validate"})),
    ("terraform plan", "terraform", frozenset({"plan", "apply"})),
]

ARM_TOKEN_PATTERNS: dict[str, list[Pattern]] = {
    "awscdk": _cdk_shaped(cli="cdk", app_entry="bin/app.js", scripts=("build", "synth")),
    # This arm's `cdk` is another binary under the same name. A bare `terraform`
    # run is not evidence, because the ticket's toolchain is cdk.
    "bridge": _cdk_shaped(cli="cdk", app_entry="bin/app.js", scripts=("build", "synth")),
    "terraconstructs": _cdk_shaped(cli="cdktn", app_entry="main.js", scripts=("synth",)),
    "hcl-raw": _HCL_PATTERNS,
    "hcl-modules": _HCL_PATTERNS,
}

KNOWN_ARMS = sorted(ARM_TOKEN_PATTERNS)

# Heredoc opener: `<<WORD`, `<<-WORD` (tab-strip form), `<<'WORD'`, `<<"WORD"`.
# Captures (dash, tag) so `_segments` can locate the matching terminator line
# and excise the whole heredoc BODY (never real command text — it's data
# being written/piped, see module docstring) before segmenting.
_HEREDOC_OPEN_RE = re.compile(r"<<(-)?\s*(?:(['\"])([A-Za-z_][A-Za-z0-9_]*)\2|([A-Za-z_][A-Za-z0-9_]*))")

# Wrappers peeled off the front of a tokenized segment before checking
# argv[0] against a pattern's required tool name — see module docstring.
_ENV_ASSIGNMENT_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*=")
_SINGLE_TOKEN_WRAPPERS = {"sudo", "env"}
_PACKAGE_RUNNER_SUBCOMMANDS = {"exec", "dlx", "run"}
_PACKAGE_RUNNERS = {"pnpm", "yarn", "npm"}

# `timeout`/`nice`/`ionice`/`stdbuf` all take a run of leading flags (some
# with attached or space-separated values, e.g. `-n 10`, `--signal=KILL`)
# and/or a bare numeric argument (timeout's DURATION, nice's niceness level)
# before the real command's own argv[0] — e.g. `timeout 600 cdk synth`,
# `nice -n 10 cdk synth`, `ionice -c2 -n7 cdk synth`, `stdbuf -oL cdk synth`.
_MULTI_ARG_WRAPPERS = {"timeout", "nice", "ionice", "stdbuf"}
_WRAPPER_NUMERIC_ARG_RE = re.compile(r"^\d+(?:\.\d+)?[smhd]?$")

# Shells whose `-c '<command string>'` form embeds a real command as a
# single quoted argument rather than as separate argv tokens — recursed
# into by `_matches` so `bash -c 'cdk synth'` is credited like a direct
# invocation (see module docstring).
_SHELL_C_INVOKERS = {"bash", "sh", "zsh", "ksh", "dash"}

# Leading shell-syntax tokens that can precede a real command in the same
# segment without being a wrapper *around* it — a subshell opener glued to
# the next token (`(cd app && cdk synth)` splits into segments `(cd app`
# and `cdk synth)`, so the trailing `)` needs stripping too) or a
# compound-statement keyword (`if ...; then cdk synth; fi`, `for x; do cdk
# synth; done`, `... else cdk synth; fi`) whose own segment starts with the
# keyword once `_segments` has split on the surrounding `;`.
_LEADING_STRIP_TOKENS = {"(", "then", "do", "else"}

# npm package name -> the CLI binary npx/`pnpm|yarn dlx` execs for it, for the
# arm CLIs whose package and binary names differ. Without an entry, a trial that
# deployed with `npx cdktn-cli deploy` or `npx aws-cdk@2 deploy` reads as a bypass.
_NPM_PACKAGE_BIN_ALIASES = {"aws-cdk": "cdk", "cdktn-cli": "cdktn"}

# node options that run no script file (inline code, syntax check), and options
# whose value is the next token.
_NODE_NO_SCRIPT_FLAGS = {"-e", "--eval", "-p", "--print", "-pe", "-c", "--check"}
_NODE_VALUE_FLAGS = {"-r", "--require", "--import", "--loader", "--experimental-loader", "-C", "--conditions"}


def _strip_npm_version_spec(token: str) -> str:
    """``pkg@2`` -> ``pkg``, ``@scope/pkg@1.2.3`` -> ``@scope/pkg``, a
    bare ``pkg`` (no version) -> unchanged. Only strips a version suffix
    introduced by an ``@`` that is not the token's own leading scope
    marker."""
    if token.startswith("@"):
        idx = token.rfind("@")
        return token[:idx] if idx > 0 else token
    idx = token.find("@")
    return token[:idx] if idx > 0 else token


def _resolve_npm_package_token(token: str) -> str:
    """Resolve an npx/dlx package argument (possibly versioned) to the CLI
    binary name it actually execs, per ``_NPM_PACKAGE_BIN_ALIASES``."""
    return _NPM_PACKAGE_BIN_ALIASES.get(_strip_npm_version_spec(token), _strip_npm_version_spec(token))


# FALLBACK PATH ONLY — consulted by `_classify_evidence_status` solely when
# `_extract_structured_exit_code` returned `None` for the step (see the
# module docstring's "Structured exit codes"/"Residual channel"
# paragraphs). Observation-text signals that a positionally-matched tool
# call never actually ran the real tool (the container/toolchain was
# unavailable), distinct from the tool running and genuinely failing. The
# agent's own Bash command chooses what text lands in `observation.content`
# (ATIF's ObservationResult has no structured exit-code/status field of its
# own to read instead — harbor/models/trajectories/observation_result.py —
# and the harness that DOES carry a structured exit code, claude_code.py's
# `_format_tool_result`, puts it on the STEP's `extra.metadata`, which is
# now read directly by `_extract_structured_exit_code`, but isn't
# guaranteed present for every agent/producer or when a step's `extra`
# would be ambiguous across multiple tool calls), so free-text matching
# here MUST stay anchored, not a bare substring search anywhere in the text
# — otherwise an agent (or a task whose legitimate output happens to
# mention a phrase like "no such file or directory" from an ordinary
# ENOENT) can self-void its own trial. Two anchors, both required (see
# `_classify_evidence_status`):
#   - "command not found"/"not found" must be immediately attached to the
#     SPECIFIC matched tool's own name, at the START of the observation
#     (`bash: cdk: command not found`, `cdk: command not found`,
#     `zsh: command not found: cdk`, ...) — never a bare substring, and
#     never satisfied by a different word ("no such file or directory" is
#     dropped entirely: it's ordinary Node/cdk ENOENT chatter, not a missing
#     toolchain signal).
#   - An exit-code phrase (127/137) must be the observation's TERMINAL
#     (last non-blank) line, matching a real status-line shape (`Exit code
#     127`, `exited (137)`, `[exit_code] 127` — the last is literally what
#     claude_code.py's own `_format_tool_result` emits), not merely
#     mentioned anywhere in running prose ("...exit 137 mentioned in the
#     log" does not qualify).
_GENERIC_FAILURE_RE = re.compile(
    r"\berror\b|\bfailed\b|\btraceback\b|\bexit(?:ed)? \(?[1-9]\d*\)?\b|\bnon-zero exit\b",
    re.IGNORECASE,
)

_SHELL_PREFIX = r"(?:\S*(?:ba)?sh\S*\s*:\s*)?(?:\d+\s*:\s*)?"


def _tool_missing_pattern(tool: str) -> re.Pattern[str]:
    """Build a pattern anchored to THIS specific matched tool's own name,
    required at the start of the observation text (see module-level comment
    above `_GENERIC_FAILURE_RE`)."""
    t = re.escape(tool)
    return re.compile(
        rf"^\s*{_SHELL_PREFIX}(?:{t}\s*:\s*(?:command not found|not found)\b"
        rf"|command not found\s*:\s*{t}\b)",
        re.IGNORECASE,
    )


_EXIT_CODE_LINE_RE = re.compile(
    r"^\[?exit(?:ed)?(?:[\s_]*code)?\]?\s*:?\s*\(?(\d+)\)?\]?$",
    re.IGNORECASE,
)
_SIGKILL_WORD_RE = re.compile(r"(?<!not )\bkilled\b|oomkilled", re.IGNORECASE)


def _terminal_exit_code(text: str) -> int | None:
    """The observation's last non-blank line, IFF that whole line is (only)
    an exit-code status report — not a phrase merely occurring somewhere in
    the middle of unrelated prose. Returns ``None`` otherwise."""
    lines = [ln.strip() for ln in text.strip().splitlines() if ln.strip()]
    if not lines:
        return None
    m = _EXIT_CODE_LINE_RE.match(lines[-1])
    return int(m.group(1)) if m else None


def _terminal_line(text: str) -> str:
    lines = [ln.strip() for ln in text.strip().splitlines() if ln.strip()]
    return lines[-1] if lines else ""


def _segments(command: str) -> list[str]:
    """Split a Bash command string into independently-checked segments so
    "cat foo.tf && terraform validate" is credited (segment 2 matches) but a
    pattern spanning two unrelated segments (e.g. "terraform" in segment 1,
    unrelated "plan" in segment 2 talking about something else) is not.

    Character-level scan (not a raw regex split on ``&&``/``||``/``;``/``|``/
    newline) so quoting and heredocs are respected:

    - A ``;``/``|``/``\\n`` (or ``&&``/``||``) sitting *inside* a quoted
      string never splits — the whole quoted argument stays one token, so
      ``echo "step 1: edit\\ncdk synth\\ndone"`` is one segment (argv[0]
      ``echo``), not three, one of which would otherwise spuriously read as
      a bare ``cdk synth`` invocation.
    - A heredoc body (``<<WORD`` ... terminator line) is excised entirely
      before segmenting — it's data being written to a file/piped to a
      command, never a command itself, so ``cat > NOTES.md <<'EOF'\\ncdk
      synth\\nEOF`` must not credit "cdk synth" as evidence. The heredoc's
      OPENING marker line is kept (so `cat`/`terraform`/etc as the real
      argv[0] of that segment still matches normally); only the body +
      terminator are dropped. The newline immediately after the terminator
      is left in place (not consumed as part of the excision) so it still
      acts as a normal segment break — a real command following a heredoc
      on the next line (``cat >x <<EOF\\n...\\nEOF\\ncdk synth``) still
      forms its own, correctly-segmented, evidence-eligible segment.
    - A ``#`` outside quotes starts a comment that runs to (but does not
      consume) the next newline, matching ``shlex.split(..., comments=True)``
      semantics for the eventual per-segment tokenization.
    """
    segments: list[str] = []
    current: list[str] = []
    quote: str | None = None
    i = 0
    n = len(command)

    def flush() -> None:
        text = "".join(current).strip()
        if text:
            segments.append(text)
        current.clear()

    while i < n:
        ch = command[i]

        if quote is not None:
            current.append(ch)
            if ch == quote:
                quote = None
            elif quote == '"' and ch == "\\" and i + 1 < n:
                current.append(command[i + 1])
                i += 1
            i += 1
            continue

        if ch in ("'", '"'):
            quote = ch
            current.append(ch)
            i += 1
            continue

        if ch == "\\" and i + 1 < n:
            current.append(ch)
            current.append(command[i + 1])
            i += 2
            continue

        if ch == "#":
            while i < n and command[i] != "\n":
                i += 1
            continue

        if command.startswith("<<", i):
            m = _HEREDOC_OPEN_RE.match(command, i)
            if m:
                dash = m.group(1) == "-"
                tag = m.group(3) or m.group(4)
                current.append(command[i : m.end()])
                i = m.end()
                nl = command.find("\n", i)
                if nl == -1:
                    i = n
                else:
                    body_start = nl + 1
                    if dash:
                        term_re = re.compile(r"^[ \t]*" + re.escape(tag) + r"[ \t]*$", re.MULTILINE)
                    else:
                        term_re = re.compile(r"^" + re.escape(tag) + r"[ \t]*$", re.MULTILINE)
                    term_m = term_re.search(command, body_start)
                    i = term_m.end() if term_m else n
                continue

        if command.startswith("&&", i):
            flush()
            i += 2
            continue
        if command.startswith("||", i):
            flush()
            i += 2
            continue
        if ch in (";", "|", "\n"):
            flush()
            i += 1
            continue

        current.append(ch)
        i += 1

    flush()
    return segments


def _peel_wrappers(tokens: list[str]) -> list[str]:
    """Strip leading env-assignments/sudo/env/npx/pnpm-yarn-npm-exec-dlx-run
    wrappers so the tool's own argv[0] is exposed for comparison. A segment
    like "cd X && terraform validate" never reaches here with the "cd X"
    part attached — `_segments` already splits on `&&`/`;`/`|` — so `cd` is
    not peeled here; it simply forms its own (non-matching) segment.
    """
    tokens = list(tokens)
    changed = True
    while tokens and changed:
        changed = False
        while tokens and _ENV_ASSIGNMENT_RE.match(tokens[0]):
            tokens.pop(0)
            changed = True
        if not tokens:
            break
        head = tokens[0]
        if head in _SINGLE_TOKEN_WRAPPERS:
            tokens.pop(0)
            changed = True
            continue
        if head == "npx":
            tokens.pop(0)
            while tokens and tokens[0].startswith("-"):
                tokens.pop(0)
            if tokens:
                tokens[0] = _resolve_npm_package_token(tokens[0])
            changed = True
            continue
        if head in _PACKAGE_RUNNERS and len(tokens) > 1 and tokens[1] in _PACKAGE_RUNNER_SUBCOMMANDS:
            subcommand = tokens[1]
            tokens = tokens[2:]
            if subcommand == "dlx" and tokens:
                tokens[0] = _resolve_npm_package_token(tokens[0])
            elif subcommand == "run" and tokens:
                tokens[0] = _NPM_SCRIPT_PREFIX + tokens[0]
                return tokens
            changed = True
            continue
        if head in _MULTI_ARG_WRAPPERS:
            tokens.pop(0)
            while tokens and (tokens[0].startswith("-") or _WRAPPER_NUMERIC_ARG_RE.match(tokens[0])):
                tokens.pop(0)
            changed = True
            continue
    return tokens


def _tool_argv(seg: str) -> list[str]:
    """Tokenize one command segment into its effective argv, wrappers
    peeled. Returns ``[]`` if the segment is empty/comment-only or cannot be
    safely tokenized (e.g. unbalanced quotes) — such a segment is credited
    to no pattern rather than raising, since a malformed fragment is not
    positive evidence of anything.

    Before tokenizing, a leading run of ``(`` and a trailing run of ``)``
    are stripped from the raw segment text (string-level, so a subshell
    opener glued to the next word — ``(cd app`` from ``(cd app && cdk
    synth)`` — is handled the same as a spaced one), and after tokenizing,
    a leading ``then``/``do``/``else`` keyword token is stripped (see
    ``_LEADING_STRIP_TOKENS``) — both cases only arise because `_segments`
    split a compound-statement/subshell command on its `;`/`&&`/`|`, not
    because they're wrappers *around* a command the way `sudo`/`npx` are.
    """
    seg = seg.strip().lstrip("(").rstrip(")")
    try:
        tokens = shlex.split(seg, comments=True)
    except ValueError:
        return []
    while tokens and tokens[0] in _LEADING_STRIP_TOKENS:
        tokens.pop(0)
    return _peel_wrappers(tokens)


def _app_entry_token(argv: list[str]) -> str | None:
    """``app-entry:<path>`` when ``argv`` is node running a script file, with the
    path relative to the workspace; ``None`` for anything else.

    Only node: it is the runtime every CDK-shaped arm's ``app`` command uses.
    The caller compares the path with the arm's declared entry, so ``node -e``,
    ``node script.js`` and an entry-named file in another directory never match.
    """
    if Path(argv[0]).name != "node":
        return None
    args = iter(argv[1:])
    for arg in args:
        if arg.split("=", 1)[0] in _NODE_NO_SCRIPT_FLAGS:
            return None
        if arg in _NODE_VALUE_FLAGS:
            next(args, None)
        elif not arg.startswith("-"):
            script = posixpath.normpath(arg).removeprefix(_WORKSPACE_DIR)
            return _APP_ENTRY_PREFIX + (script if posixpath.splitext(script)[1] else script + ".js")
    return None


_MAX_SHELL_C_RECURSION_DEPTH = 5


def _matches(
    patterns: list[Pattern], command: str, _depth: int = 0
) -> list[tuple[str, str, str]]:
    """Returns ``(pattern_name, segment_text, matched_tool_basename)``
    triples — the tool basename is threaded through to
    ``_classify_evidence_status`` so its "command not found" anchor checks
    THIS call's own matched tool name, not a generic phrase.

    A segment whose resolved argv[0] is a shell (``bash``/``sh``/``zsh``/
    ``ksh``/``dash``) invoked with ``-c '<command string>'`` is recursed
    into (the quoted argument is re-segmented and matched the same way),
    so ``bash -c 'cdk synth'`` is credited exactly like a direct
    invocation. ``_depth`` bounds the recursion (nested ``bash -c 'bash -c
    ...'``) so a pathological/malicious trajectory can't cause unbounded
    recursion.
    """
    if _depth > _MAX_SHELL_C_RECURSION_DEPTH:
        return []
    hits: list[tuple[str, str, str]] = []
    for seg in _segments(command):
        argv = _tool_argv(seg)
        if not argv:
            continue
        tool = Path(argv[0]).name
        rest = argv[1:]
        if tool in _SHELL_C_INVOKERS and "-c" in rest:
            c_idx = rest.index("-c")
            if c_idx + 1 < len(rest):
                inner_command = rest[c_idx + 1]
                hits.extend(_matches(patterns, inner_command, _depth=_depth + 1))
        app_entry = _app_entry_token(argv)
        for name, tool_name, subcommands in patterns:
            if tool_name not in (tool, app_entry):
                continue
            if subcommands is not None and not (subcommands & set(rest)):
                continue
            hits.append((name, seg.strip(), tool))
    return hits


def _observation_text(observation: dict[str, Any] | None) -> str:
    if not observation:
        return ""
    content = observation.get("content")
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts = [p.get("text", "") for p in content if isinstance(p, dict) and isinstance(p.get("text"), str)]
        return "\n".join(parts)
    return ""


def _extract_structured_exit_code(step: dict[str, Any]) -> int | None:
    """The structured Bash exit code Harbor's ``claude_code.py``
    ``_format_tool_result`` attaches to a tool-call STEP's
    ``extra.metadata.tool_use_result`` (``exitCode``/``exit_code``) — see
    the module docstring's "Structured exit codes" paragraph and
    ``gates/RECON.md`` §3.

    Only trusted when the step carries exactly ONE tool call, so there is
    no ambiguity about which call the code belongs to (``extra`` is a
    step-level field). Returns ``None`` when absent, non-numeric, or
    ambiguous, in which case callers fall back to text-based
    classification (the residual channel documented in the module
    docstring).
    """
    tool_calls = step.get("tool_calls") or []
    if len(tool_calls) != 1:
        return None
    extra = step.get("extra")
    if not isinstance(extra, dict):
        return None
    metadata = extra.get("metadata")
    if not isinstance(metadata, dict):
        return None
    tool_use_result = metadata.get("tool_use_result")
    if not isinstance(tool_use_result, dict):
        return None
    code = tool_use_result.get("exitCode", tool_use_result.get("exit_code"))
    if isinstance(code, bool) or not isinstance(code, int):
        return None
    return code


def _classify_evidence_status(
    observation: dict[str, Any] | None, tool: str, structured_exit_code: int | None = None
) -> str:
    """Classify one matched Bash call's outcome.

    ``tool`` is the specific tool basename THIS call positionally matched
    (e.g. ``"cdk"``/``"terraform"``) — the "command not found" check is
    anchored to that exact name, never a bare substring search, so the
    agent's own free-text observation content can't self-void the trial by
    mentioning an unrelated phrase (see the anchoring comment above
    ``_tool_missing_pattern``).

    ``structured_exit_code``, when not ``None`` (see
    ``_extract_structured_exit_code``), is TRUSTED OUTRIGHT and decides the
    result — no free-text classification is consulted at all, so an
    agent's own observation text can no longer override a real exit code
    (the finding this parameter closes: a forged ``bash: cdk: command not
    found`` printed after a genuine, successful run could otherwise still
    route the trial to invalid-infra). When it is ``None`` (no structured
    signal — see the module docstring's "Residual channel" paragraph),
    behavior is unchanged from before: classify from the observation text.

    Returns one of ``ok`` / ``failed`` / ``missing`` / ``sigkill`` / ``unknown``.
    ``unknown`` (no observation captured at all, and no structured exit
    code) is treated as non-degrading by callers — the pre-existing, more
    permissive behavior — since its absence is not positive evidence the
    toolchain was unavailable.
    """
    if structured_exit_code is not None:
        if structured_exit_code == 127:
            return "missing"
        if structured_exit_code == 137:
            return "sigkill"
        if structured_exit_code == 0:
            return "ok"
        return "failed"
    text = _observation_text(observation)
    if not text:
        return "unknown"
    if _tool_missing_pattern(tool).match(text.strip()):
        return "missing"
    exit_code = _terminal_exit_code(text)
    if exit_code == 127:
        return "missing"
    if exit_code == 137:
        return "sigkill"
    if _SIGKILL_WORD_RE.search(_terminal_line(text)):
        return "sigkill"
    if _GENERIC_FAILURE_RE.search(text):
        return "failed"
    return "ok"


# Private annotation `audit_trial` stamps onto each ATIF step of a MERGED
# multi-step trajectory, so evidence drawn from the concatenation can name the
# trial step it came from. Never present on a single-step trial's steps (and
# never written to disk -- the annotation is applied to in-memory copies), which
# is what keeps a single-step audit record byte-identical.
_STEP_NAME_KEY = "_cdktn_step_name"


def iter_bash_calls(trajectory: dict[str, Any]) -> Iterable[dict[str, Any]]:
    """Yield ``{step_id, step_name, tool_call_id, command, observation,
    structured_exit_code}`` for every Bash tool call. ``observation`` is the
    matching ``ObservationResult`` dict (joined via
    ``observation.results[].source_call_id == tool_call_id``, per Harbor's
    ATIF schema) or ``None`` if the step carries no observation for that
    call. ``structured_exit_code`` is the step's structured exit code (see
    ``_extract_structured_exit_code``), or ``None`` if unavailable/ambiguous.

    ``step_name`` is the TRIAL step (``steps/<name>/``) the ATIF step came
    from, and is ``None`` for anything but a merged multi-step trajectory --
    ATIF's own ``step_id`` is a per-trajectory counter that RESTARTS at 1 in
    every trial step (a fresh ``claude --print`` session per step, DECISIONS.md
    Amendment 26), so in a concatenation it is not a unique key. See
    ``audit_trial``.
    """
    for step in trajectory.get("steps") or []:
        step_id = step.get("step_id")
        step_name = step.get(_STEP_NAME_KEY)
        structured_exit_code = _extract_structured_exit_code(step)
        obs_by_call_id: dict[str, dict[str, Any]] = {}
        for res in (step.get("observation") or {}).get("results") or []:
            call_id = res.get("source_call_id")
            if call_id is not None:
                obs_by_call_id[call_id] = res
        for tc in step.get("tool_calls") or []:
            function_name = (tc.get("function_name") or "").strip()
            if function_name.lower() != "bash":
                continue
            arguments = tc.get("arguments") or {}
            command = arguments.get("command")
            if isinstance(command, str) and command.strip():
                tool_call_id = tc.get("tool_call_id")
                yield {
                    "step_id": step_id,
                    "step_name": step_name,
                    "tool_call_id": tool_call_id,
                    "command": command,
                    "observation": obs_by_call_id.get(tool_call_id),
                    "structured_exit_code": structured_exit_code,
                }


_DEGRADED_STATUSES = frozenset({"missing", "sigkill"})


def audit_trajectory(trajectory: dict[str, Any], arm: str) -> dict[str, Any]:
    """Audit an already-parsed ATIF trajectory dict for arm-toolchain evidence.

    Returns ``{valid, evidence, degraded, degraded_kind, reason, arm,
    bash_call_count}``.

    ``evidence`` entries each carry a ``status`` (``ok``/``failed``/
    ``missing``/``sigkill``/``unknown``, see ``_classify_evidence_status``), and
    -- only for the merged multi-step trajectory ``audit_trial`` builds -- a
    ``step_name`` naming the trial step the call came from. The key is absent
    (not ``None``) otherwise, so a single-step record is byte-identical.

    ``valid`` is True iff at least one Bash call matched the arm's toolchain
    pattern(s) AND was not exclusively evidenced as unavailable (``missing``/
    ``sigkill``) — a matched call that genuinely ran and failed (``failed``)
    still counts, per the module docstring.

    ``degraded`` is True iff there IS pattern-matching evidence but every
    single matched call was ``missing``/``sigkill`` — i.e. the agent did try
    the arm's own tool, but the tool itself was never actually available to
    run. This is a different failure mode from a bypass (the agent never
    tried) and callers (``emit_result.py``) route it to invalid-infra rather
    than invalid-bypass.
    """
    if arm not in ARM_TOKEN_PATTERNS:
        raise ValueError(f"unknown arm {arm!r} (known: {KNOWN_ARMS})")

    patterns = ARM_TOKEN_PATTERNS[arm]
    bash_calls = list(iter_bash_calls(trajectory))

    evidence: list[dict[str, Any]] = []
    for call in bash_calls:
        for name, seg, tool in _matches(patterns, call["command"]):
            status = _classify_evidence_status(call["observation"], tool, call["structured_exit_code"])
            entry: dict[str, Any] = {
                "step_id": call["step_id"],
                "tool_call_id": call["tool_call_id"],
                "pattern": name,
                "command": seg[:300],
                "status": status,
            }
            if call.get("step_name") is not None:
                entry["step_name"] = call["step_name"]
            evidence.append(entry)

    has_evidence = len(evidence) > 0
    degrading = [e for e in evidence if e["status"] in _DEGRADED_STATUSES]
    live = [e for e in evidence if e["status"] not in _DEGRADED_STATUSES]
    degraded = has_evidence and not live
    valid = len(live) > 0

    expected = ", ".join(name for name, _, _ in patterns)
    if valid:
        matched_kinds = sorted({e["pattern"] for e in live})
        reason = (
            f"{arm} toolchain invoked: {', '.join(matched_kinds)} "
            f"({len(live)} matching Bash call(s) of {len(bash_calls)} total)"
        )
    elif degraded:
        degraded_kind = degrading[0]["status"]
        matched_kinds = sorted({e["pattern"] for e in degrading})
        reason = (
            f"{arm} toolchain invoked ({', '.join(matched_kinds)}) but never actually ran "
            f"({degraded_kind}: {degrading[0]['command'][:120]!r}) — degraded arm, not a bypass"
        )
    else:
        reason = (
            f"invalid-bypass: no {arm} toolchain command found in trajectory "
            f"(checked {len(bash_calls)} Bash call(s); expected one of: {expected})"
        )

    return {
        "valid": valid,
        "evidence": evidence,
        "degraded": degraded,
        "degraded_kind": degrading[0]["status"] if degraded else None,
        "reason": reason,
        "arm": arm,
        "bash_call_count": len(bash_calls),
    }


def resolve_step_names(trial_dir: str | Path) -> list[str]:
    """Ordered per-step output-dir names under ``<trial_dir>/steps/``.

    A multi-step trial relocates ``agent/``, ``verifier/`` and ``artifacts/``
    into ``steps/<name>/`` after each step
    (``harbor/trial/multi_step.py::_archive_step_outputs``), so every
    trial-dir reader in this repo needs to know which step dirs exist and in
    what order. Returns ``[]`` for a single-step trial dir (no ``steps/``),
    which is what keeps every single-step code path below byte-identical.

    Order comes from ``result.json``'s own ``step_results`` when it is
    readable — that is the authoritative execution order — with any remaining
    directories appended in sorted order. Sorted-name order is a correct
    fallback only because the task-dir convention numbers steps
    (``01-initial``, ``02-change-request``, per
    ``docs/design/multistep-trial-investigation.md`` §5); ``result.json`` is
    preferred precisely so a task that ignores that convention still reads in
    true execution order.
    """
    steps_dir = Path(trial_dir) / "steps"
    if not steps_dir.is_dir():
        return []
    present = {p.name for p in steps_dir.iterdir() if p.is_dir()}
    ordered: list[str] = []

    result_path = Path(trial_dir) / "result.json"
    if result_path.is_file():
        try:
            data = json.loads(result_path.read_text(errors="replace"))
        except (OSError, json.JSONDecodeError):
            data = None
        if isinstance(data, dict):
            for step_result in data.get("step_results") or []:
                if not isinstance(step_result, dict):
                    continue
                name = step_result.get("step_name")
                if name in present and name not in ordered:
                    ordered.append(name)

    ordered.extend(sorted(present - set(ordered)))
    return ordered


def resolve_trajectory_paths(trial_dir_or_file: str | Path) -> list[Path]:
    """Every trajectory belonging to one trial, in execution order.

    Single-step: exactly one (``agent/trajectory.json``). Multi-step: one per
    step that produced one (``steps/<name>/agent/trajectory.json``) — Harbor
    relocates the agent log dir into the step dir after each step, and starts
    the next step with an empty ``/logs/agent``, so a step's trajectory covers
    that step ALONE (a fresh ``claude --print`` session per step; DECISIONS.md
    Amendment 26).

    Raises:
        FileNotFoundError: if no trajectory exists anywhere under the dir.
    """
    p = Path(trial_dir_or_file)
    if p.is_file():
        return [p]

    candidates = [p / "agent" / "trajectory.json", p / "trajectory.json"]
    for c in candidates:
        if c.is_file():
            return [c]

    step_paths = [
        p / "steps" / name / "agent" / "trajectory.json"
        for name in resolve_step_names(p)
    ]
    step_paths = [c for c in step_paths if c.is_file()]
    if step_paths:
        return step_paths

    checked = ", ".join(str(c) for c in [*candidates, p / "steps" / "*" / "agent" / "trajectory.json"])
    raise FileNotFoundError(f"no trajectory.json found under {p} (checked: {checked})")


def resolve_trajectory_path(trial_dir_or_file: str | Path) -> Path:
    """The trial's first trajectory. See ``resolve_trajectory_paths``."""
    return resolve_trajectory_paths(trial_dir_or_file)[0]


# What `audit_source` on an audit record names: the file the step list was
# built from. Absent means ``trajectory`` (a record from a trial that had one
# is byte-identical to before this fallback existed).
AUDIT_SOURCE_TRAJECTORY = "trajectory"
AUDIT_SOURCE_STREAM = "claude-code-stream"

TRANSCRIPT_NAME = "claude-code.txt"


def _stringify(value: Any) -> str:
    """Harbor ``claude_code.py::_stringify``, so a non-string tool_result block
    reaches the audit as the same text a trajectory would have carried."""
    if isinstance(value, str):
        return value
    try:
        return json.dumps(value, ensure_ascii=False)
    except TypeError:
        return str(value)


def _format_tool_result(block: dict[str, Any], tool_use_result: Any) -> str | None:
    """The observation text Harbor's ``claude_code.py::_format_tool_result``
    builds for one ``tool_result`` block, reproduced so a transcript-derived
    step classifies (``_classify_evidence_status``) exactly like the ATIF step
    Harbor would have written: the block's own content, then ``[stdout]`` /
    ``[stderr]`` / ``[exit_code]`` / ``[interrupted]`` / ``[is_image]`` /
    ``[metadata]`` chunks, then ``[error] tool reported failure``.

    Both anchored free-text signals the degraded check relies on therefore
    appear in the same positions as in a trajectory: a shell's own ``cdk:
    command not found`` at the start (it is the block content), and Harbor's
    own ``[exit_code] N`` line.
    """
    parts: list[str] = []
    content = block.get("content")
    if isinstance(content, str):
        if content.strip():
            parts.append(content.strip())
    elif isinstance(content, list):
        for item in content:
            text_value = _stringify(item)
            if text_value.strip():
                parts.append(text_value.strip())
    elif content not in (None, ""):
        parts.append(_stringify(content))

    if isinstance(tool_use_result, dict):
        stdout = tool_use_result.get("stdout")
        stderr = tool_use_result.get("stderr")
        exit_code = tool_use_result.get("exitCode") or tool_use_result.get("exit_code")
        chunks: list[str] = []
        if stdout:
            chunks.append(f"[stdout]\n{stdout}".rstrip())
        if stderr:
            chunks.append(f"[stderr]\n{stderr}".rstrip())
        if exit_code not in (None, 0):
            chunks.append(f"[exit_code] {exit_code}")
        if tool_use_result.get("interrupted"):
            chunks.append(f"[interrupted] {tool_use_result['interrupted']}")
        if tool_use_result.get("isImage"):
            chunks.append(f"[is_image] {tool_use_result['isImage']}")
        remaining = {
            k: v
            for k, v in tool_use_result.items()
            if k not in {"stdout", "stderr", "exitCode", "exit_code", "interrupted", "isImage"}
        }
        if remaining:
            chunks.append(f"[metadata] {json.dumps(remaining, ensure_ascii=False)}")
        if chunks:
            parts.append("\n".join(chunks))

    if block.get("is_error") is True:
        parts.append("[error] tool reported failure")

    return "\n\n".join(p for p in parts if p).strip() or None


def steps_from_claude_code_stream(transcript_path: str | Path) -> list[dict[str, Any]]:
    """The tool-call steps of Claude Code's ``--output-format stream-json``
    transcript (``agent/claude-code.txt``), in the ATIF shape this gate reads.

    Used when Harbor produced no ``trajectory.json``: its converter rejects its
    own output on a step-id gap (``steps[N].step_id: expected N+1, got N+2``,
    see ``docs/upstream/harbor-trajectory-step-id-gap.md``), which leaves a
    complete transcript on disk and no trajectory. Pairing here is by
    ``tool_use_id`` in TRANSCRIPT ORDER — never by timestamp, which is what
    produces the gap upstream — so a result whose recorded timestamp precedes
    its own call still pairs.

    Each step carries only what the audit reads: the ``Bash`` tool call with
    its command, the matching observation text (``_format_tool_result``) and
    the raw ``tool_use_result`` under ``extra.metadata`` so
    ``_extract_structured_exit_code`` finds a structured exit code whenever
    Claude Code emitted one. ``step_id`` counts the transcript's tool calls
    from 1; it is NOT Harbor's ATIF step number, which also counts message
    steps. ``tool_call_id`` is the transcript's own ``toolu_…`` id and is the
    stable cross-reference back to the transcript.

    A call whose result never arrived is emitted last, observation-free — the
    same ``unknown`` (non-degrading) status a trajectory gives such a call.
    """
    path = Path(transcript_path)
    pending: dict[str, dict[str, Any]] = {}
    steps: list[dict[str, Any]] = []

    def emit(call_id: str, tool_name: str, arguments: Any, observation: str | None, tool_use_result: Any) -> None:
        step: dict[str, Any] = {
            "step_id": len(steps) + 1,
            "source": "agent",
            "tool_calls": [
                {
                    "tool_call_id": call_id,
                    "function_name": tool_name,
                    "arguments": arguments if isinstance(arguments, dict) else {},
                }
            ],
        }
        if observation is not None:
            step["observation"] = {"results": [{"source_call_id": call_id, "content": observation}]}
        if isinstance(tool_use_result, dict):
            step["extra"] = {"metadata": {"tool_use_result": tool_use_result}}
        steps.append(step)

    for line in path.read_text(errors="replace").splitlines():
        line = line.strip()
        if not line.startswith("{"):
            continue
        try:
            event = json.loads(line)
        except json.JSONDecodeError:
            continue
        message = event.get("message")
        if not isinstance(message, dict):
            continue
        content = message.get("content")
        if not isinstance(content, list):
            continue
        event_type = event.get("type")
        for block in content:
            if not isinstance(block, dict):
                continue
            if event_type == "assistant" and block.get("type") == "tool_use":
                call_id = block.get("id")
                if isinstance(call_id, str) and call_id:
                    pending[call_id] = block
            elif event_type == "user" and block.get("type") == "tool_result":
                call_id = block.get("tool_use_id")
                call = pending.pop(call_id, None) if isinstance(call_id, str) else None
                tool_use_result = event.get("tool_use_result", event.get("toolUseResult"))
                emit(
                    call_id if isinstance(call_id, str) else "",
                    (call or {}).get("name") or block.get("name") or "",
                    (call or {}).get("input"),
                    _format_tool_result(block, tool_use_result),
                    tool_use_result,
                )

    for call_id, block in pending.items():
        emit(call_id, block.get("name") or "", block.get("input"), None, None)
    return steps


def resolve_audit_sources(trial_dir_or_file: str | Path) -> list[tuple[Path, str]]:
    """Every file one trial can be audited from, in execution order, each
    paired with its kind (``AUDIT_SOURCE_TRAJECTORY``/``AUDIT_SOURCE_STREAM``).

    Harbor's ATIF ``trajectory.json`` is preferred wherever it exists; the
    Claude Code stream transcript beside it (``agent/claude-code.txt``) is the
    fallback for a step Harbor's converter rejected, which is a harness defect
    and not evidence about the agent. Per STEP, so a multi-step trial whose
    conversion failed on one step only is still audited over all of them —
    the same per-step resolution as ``resolve_trajectory_paths``.

    Raises:
        FileNotFoundError: if neither file exists anywhere under the dir. That
        trial stays unauditable (``audit-unavailable`` in
        ``gates/emit_result.py``).
    """
    p = Path(trial_dir_or_file)
    if p.is_file():
        kind = AUDIT_SOURCE_STREAM if p.name == TRANSCRIPT_NAME else AUDIT_SOURCE_TRAJECTORY
        return [(p, kind)]

    def first_of(agent_dir: Path) -> tuple[Path, str] | None:
        traj = agent_dir / "trajectory.json"
        if traj.is_file():
            return (traj, AUDIT_SOURCE_TRAJECTORY)
        transcript = agent_dir / TRANSCRIPT_NAME
        if transcript.is_file():
            return (transcript, AUDIT_SOURCE_STREAM)
        return None

    for agent_dir in (p / "agent", p):
        found = first_of(agent_dir)
        if found is not None:
            return [found]

    step_sources = [first_of(p / "steps" / name / "agent") for name in resolve_step_names(p)]
    present = [s for s in step_sources if s is not None]
    if present:
        return present

    checked = ", ".join(
        str(c)
        for c in [
            p / "agent" / "trajectory.json",
            p / "agent" / TRANSCRIPT_NAME,
            p / "trajectory.json",
            p / "steps" / "*" / "agent" / "trajectory.json",
        ]
    )
    raise FileNotFoundError(f"no trajectory.json or {TRANSCRIPT_NAME} found under {p} (checked: {checked})")


def _steps_from_source(path: Path, kind: str) -> list[Any]:
    if kind == AUDIT_SOURCE_STREAM:
        return list(steps_from_claude_code_stream(path))
    data = json.loads(path.read_text())
    return list(data.get("steps") or [])


def audit_trial(trial_dir_or_file: str | Path, arm: str) -> dict[str, Any]:
    """Load + audit a trial's trajectory. See ``audit_trajectory`` for the shape.

    A multi-step trial is audited over the CONCATENATION of its per-step
    trajectories, because the question this gate answers — "did this trial ever
    really invoke the arm's toolchain?" — is a trial-level question. An agent
    that ran ``terraform plan`` in step 1 and only edited files in step 2 has
    not bypassed the toolchain. Auditing each step separately would invent a
    stricter rule than the one this benchmark pre-registered.

    ``trajectory_path`` keeps naming the first file audited (unchanged for
    single-step); ``trajectory_paths`` is added ONLY when there is more than
    one, so a single-step record is byte-identical to before.

    **Transcript fallback.** A step with no ``trajectory.json`` is audited from
    the Claude Code stream transcript beside it instead
    (``steps_from_claude_code_stream``, ``resolve_audit_sources``), and the
    record then carries ``audit_source: "claude-code-stream"``; the key is
    ABSENT when every step had a trajectory. The evidence and the ``ok``/
    ``failed``/``missing``/``sigkill``/``unknown`` classification are the same
    either way — the fallback reproduces Harbor's own observation text and
    hands ``_extract_structured_exit_code`` the same ``tool_use_result`` — so
    the degraded/bypass verdict does not depend on which file was read. Where
    Claude Code emits no ``exitCode`` at all, BOTH paths fall back to the
    anchored free-text heuristics and an unclassifiable call stays ``unknown``,
    which callers treat as non-degrading: absence of an exit code is not
    positive evidence the toolchain was unavailable, and a real degraded arm
    still shows up in the observation text the agent could not suppress.

    **Concatenation needs a step key.** ATIF's ``step_id`` is a counter local to
    one trajectory and RESTARTS at 1 in every trial step (a fresh
    ``claude --print`` session per step, DECISIONS.md Amendment 26), so in the
    merged trajectory ``step_id`` values COLLIDE across steps: ``step_id: 3``
    alone cannot be traced back to a call. Each merged ATIF step is therefore
    annotated (on a shallow copy — nothing on disk is touched) with the trial
    step dir it came from, and every evidence entry drawn from it carries a
    ``step_name``. Only when merging: a single-step audit gains no new key.
    """
    sources = resolve_audit_sources(trial_dir_or_file)
    merged = len(sources) > 1
    steps: list[Any] = []
    for path, kind in sources:
        traj_steps = _steps_from_source(path, kind)
        if merged:
            # `steps/<name>/agent/<file>` -> `<name>`.
            step_name = path.parent.parent.name
            traj_steps = [
                {**s, _STEP_NAME_KEY: step_name} if isinstance(s, dict) else s
                for s in traj_steps
            ]
        steps.extend(traj_steps)
    result = audit_trajectory({"steps": steps}, arm)
    result["trajectory_path"] = str(sources[0][0])
    if merged:
        result["trajectory_paths"] = [str(p) for p, _ in sources]
    if any(kind == AUDIT_SOURCE_STREAM for _, kind in sources):
        result["audit_source"] = AUDIT_SOURCE_STREAM
    return result


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Gate 2: verify a trial's trajectory actually invoked its arm's toolchain."
    )
    parser.add_argument("trial_dir", help="Trial dir, agent/ dir, or a trajectory.json / claude-code.txt path.")
    parser.add_argument("--arm", required=True, choices=KNOWN_ARMS, help="Arm to audit against.")
    parser.add_argument("--json-out", default=None, help="Also write the JSON report to this path.")
    args = parser.parse_args(argv)

    try:
        report = audit_trial(args.trial_dir, args.arm)
    except (FileNotFoundError, json.JSONDecodeError, ValueError) as exc:
        report = {
            "valid": False,
            "evidence": [],
            "reason": f"audit error: {exc}",
            "arm": args.arm,
        }
        print(json.dumps(report, indent=2))
        if args.json_out:
            Path(args.json_out).write_text(json.dumps(report, indent=2) + "\n")
        return 2

    text = json.dumps(report, indent=2)
    print(text)
    if args.json_out:
        Path(args.json_out).write_text(text + "\n")

    return 0 if report["valid"] else 1


if __name__ == "__main__":
    sys.exit(main())
