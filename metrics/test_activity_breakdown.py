"""Tests for metrics/activity_breakdown.py and metrics/activity_rules.yaml."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from metrics.activity_breakdown import (
    _cell,
    AgentTrace,
    AtifReader,
    ClaudeCodeStreamReader,
    ToolCall,
    build_activity_breakdown,
    categorize,
    index_trials,
    load_rules,
    read_trial,
    render_activity_breakdown,
)

RULES = load_rules()


def shell(cmd: str) -> ToolCall:
    return ToolCall(kind="shell", tool="Bash", target=cmd, result_chars=0)


# One real command per rule, from battery trajectories.
@pytest.mark.parametrize(
    ("arm", "command", "category"),
    [
        ("hcl-raw", "terraform apply -auto-approve -input=false 2>&1 | tail -40", "deploy"),
        ("hcl-raw", "terraform -chdir=stack destroy -auto-approve", "deploy"),
        ("awscdk", "npx cdk deploy --require-approval never 2>&1 | tail -30", "deploy"),
        ("terraconstructs", "npx cdktn deploy --auto-approve", "deploy"),
        ("hcl-raw", "terraform providers schema -json | jq '.provider_schemas | keys'", "lib-read"),
        ("hcl-raw", "terraform init -input=false -no-color 2>&1 | tail -40", "build/plan"),
        ("hcl-raw", "terraform validate && terraform plan -input=false", "build/plan"),
        ("awscdk", "npm run synth 2>&1 | tail -20", "build/plan"),
        ("terraconstructs", "npx tsc --noEmit -p .", "build/plan"),
        ("hcl-raw", "cat > main.tf <<'EOF'\nresource \"x\" \"y\" {}\nEOF", "edit"),
        ("terraconstructs", "find node_modules/terraconstructs/lib -iname '*bucket*'", "lib-read"),
        ("terraconstructs", "sed -n '1,100p' function.d.ts", "lib-read"),
        ("terraconstructs", "node -e \"const c=require('cdktn'); console.log(Object.keys(c.Fn))\"", "lib-read"),
        ("hcl-modules", "find /opt/terraform-plugin-mirror -maxdepth 4", "lib-read"),
        (
            "hcl-modules",
            "curl -s http://tf-registry:8081/v1/modules/terraform-aws-modules/acm/aws/versions",
            "lib-read",
        ),
        ("hcl-modules", "cat /tmp/mods/acm/variables.tf", "lib-read"),
        ("hcl-modules", "grep -n 'variable' /tmp/r53/variables.tf", "lib-read"),
        ("hcl-modules", "cat /etc/terraform.d/cli.tfrc", "project-read"),
        ("hcl-raw", "aws s3api get-bucket-notification-configuration --bucket b", "aws-cli"),
        ("hcl-raw", "curl -s https://abc.execute-api.us-east-1.amazonaws.com/prod/hello", "aws-cli"),
        ("hcl-raw", "ls -la && cat provider.tf", "project-read"),
        ("terraconstructs", "cd /app/project && grep -n Bucket lib/scenario-stack.ts", "project-read"),
        ("hcl-raw", "rm -rf .terraform .terraform.lock.hcl", "other-shell"),
        ("hcl-raw", "", "other-shell"),
    ],
)
def test_shell_categories(arm: str, command: str, category: str) -> None:
    assert categorize(shell(command), arm, RULES) == category


def test_registry_and_tmp_are_library_only_on_hcl_modules() -> None:
    cmd = "cat /tmp/mods/acm/variables.tf"
    assert categorize(shell(cmd), "hcl-modules", RULES) == "lib-read"
    assert categorize(shell(cmd), "hcl-raw", RULES) == "project-read"


@pytest.mark.parametrize(
    ("kind", "target", "category"),
    [
        ("read", "/app/project/node_modules/aws-cdk-lib/aws-s3/lib/bucket.d.ts", "lib-read"),
        ("read", "/app/project/main.tf", "project-read"),
        ("search", '{"path": "node_modules/terraconstructs", "pattern": "Bucket"}', "lib-read"),
        ("search", '{"pattern": "Bucket"}', "project-read"),
        ("edit", "/app/project/main.tf", "edit"),
        ("other", "", "other-tool"),
    ],
)
def test_non_shell_kinds(kind: str, target: str, category: str) -> None:
    assert categorize(ToolCall(kind, "T", target, 0), "awscdk", RULES) == category


def test_rules_reject_unknown_category(tmp_path: Path) -> None:
    bad = Path(__file__).with_name("activity_rules.yaml").read_text().replace(
        "category: deploy", "category: shipping", 1
    )
    (tmp_path / "r.yaml").write_text(bad)
    with pytest.raises(ValueError, match="shipping"):
        load_rules(tmp_path / "r.yaml")


# ---------------------------------------------------------------------------
# Readers
# ---------------------------------------------------------------------------


def atif(steps: list[dict], agent: str = "claude-code") -> dict:
    return {"schema_version": "ATIF-v1.2", "agent": {"name": agent}, "steps": steps}


def atif_call(step_id: int, ts: str, call_id: str, name: str, args: dict, content: str) -> dict:
    return {
        "step_id": step_id,
        "timestamp": ts,
        "source": "agent",
        "tool_calls": [{"tool_call_id": call_id, "function_name": name, "arguments": args}],
        "observation": {"results": [{"source_call_id": call_id, "content": content}]},
    }


ATIF_STEPS = [
    {"step_id": 1, "timestamp": "2026-01-01T00:00:00Z", "source": "user", "message": "do it"},
    {
        "step_id": 2,
        "timestamp": "2026-01-01T00:00:01Z",
        "source": "agent",
        "metrics": {"prompt_tokens": 1000, "completion_tokens": 10},
    },
    atif_call(3, "2026-01-01T00:00:02Z", "a", "Read", {"file_path": "node_modules/x/index.d.ts"}, "x" * 500),
    {
        "step_id": 4,
        "timestamp": "2026-01-01T00:00:05Z",
        "source": "agent",
        "metrics": {"prompt_tokens": 3000, "completion_tokens": 10},
    },
    atif_call(5, "2026-01-01T00:00:06Z", "b", "Bash", {"command": "terraform apply -auto-approve"}, "ok"),
    {"step_id": 6, "timestamp": "2026-01-01T00:01:06Z", "source": "agent", "message": "done"},
]


def write_atif(agent_dir: Path, steps: list[dict] = ATIF_STEPS, agent: str = "claude-code") -> None:
    agent_dir.mkdir(parents=True, exist_ok=True)
    (agent_dir / "trajectory.json").write_text(json.dumps(atif(steps, agent)))


def stream_lines() -> list[dict]:
    use = {"type": "tool_use", "id": "t1", "name": "Bash", "input": {"command": "npx cdk deploy"}}
    usage = {"input_tokens": 5, "cache_read_input_tokens": 100, "cache_creation_input_tokens": 20}
    return [
        {"type": "system", "subtype": "init", "timestamp": "2026-01-01T00:00:00Z"},
        {"type": "assistant", "timestamp": "2026-01-01T00:00:01Z",
         "message": {"id": "m1", "usage": usage, "content": [{"type": "thinking"}]}},
        {"type": "assistant", "timestamp": "2026-01-01T00:00:02Z",
         "message": {"id": "m1", "usage": usage, "content": [use]}},
        {"type": "user", "timestamp": "2026-01-01T00:00:32Z",
         "message": {"content": [{"type": "tool_result", "tool_use_id": "t1",
                                  "content": [{"type": "text", "text": "deployed"}]}]}},
        {"type": "result", "subtype": "success", "timestamp": "2026-01-01T00:00:40Z"},
    ]


def write_stream(agent_dir: Path) -> None:
    agent_dir.mkdir(parents=True, exist_ok=True)
    (agent_dir / "claude-code.txt").write_text(
        "\n".join(json.dumps(x) for x in stream_lines()) + "\nnot json\n"
    )


def test_atif_reader(tmp_path: Path) -> None:
    write_atif(tmp_path)
    trace = AtifReader().read(tmp_path, RULES)
    assert trace is not None
    assert trace.turns == 2
    assert trace.context_tokens == [1000, 3000]
    assert [(c.kind, c.result_chars, c.seconds) for c in trace.calls] == [
        ("read", 500, 3.0),
        ("shell", 2, 60.0),
    ]
    assert trace.wall_seconds == 66.0


def test_atif_reader_unknown_harness_tools_are_other(tmp_path: Path) -> None:
    write_atif(tmp_path, agent="some-other-agent")
    trace = AtifReader().read(tmp_path, RULES)
    assert {c.kind for c in trace.calls} == {"other"}


def test_stream_reader_counts_a_message_once(tmp_path: Path) -> None:
    write_stream(tmp_path)
    trace = ClaudeCodeStreamReader().read(tmp_path, RULES)
    assert trace.turns == 1
    assert trace.context_tokens == [125]
    (call,) = trace.calls
    assert (call.kind, call.target, call.result_chars, call.seconds) == (
        "shell", "npx cdk deploy", len("deployed"), 30.0,
    )
    assert trace.wall_seconds == 40.0


def test_readers_return_none_without_their_file(tmp_path: Path) -> None:
    assert AtifReader().read(tmp_path, RULES) is None
    assert ClaudeCodeStreamReader().read(tmp_path, RULES) is None


def test_read_trial_prefers_atif_and_falls_back_to_stream(tmp_path: Path) -> None:
    write_atif(tmp_path / "a" / "agent")
    write_stream(tmp_path / "a" / "agent")
    assert read_trial(tmp_path / "a", RULES).source == "atif"
    write_stream(tmp_path / "b" / "agent")
    assert read_trial(tmp_path / "b", RULES).source == "claude-code-stream"


def test_read_trial_sums_steps(tmp_path: Path) -> None:
    write_atif(tmp_path / "steps" / "01-a" / "agent")
    write_stream(tmp_path / "steps" / "02-b" / "agent")
    trace = read_trial(tmp_path, RULES)
    assert trace.turns == 3
    assert len(trace.calls) == 3
    assert trace.wall_seconds == 106.0
    assert trace.source == "atif+claude-code-stream"


def test_read_trial_refuses_a_partial_sum(tmp_path: Path) -> None:
    write_atif(tmp_path / "steps" / "01-a" / "agent")
    (tmp_path / "steps" / "02-b" / "agent").mkdir(parents=True)
    assert read_trial(tmp_path, RULES) is None


# ---------------------------------------------------------------------------
# Aggregation
# ---------------------------------------------------------------------------


def row(trial_id: str, arm: str = "hcl-raw", form: str = "greenfield", validity: str = "valid") -> dict:
    return {
        "trial_id": trial_id,
        "arm": arm,
        "model": "m",
        "harness": "empty",
        "effort": "medium",
        "scenario_form": form,
        "validity_class": validity,
    }


def make_job(root: Path, trial_ids: list[str]) -> Path:
    run = root / "job" / "2026-01-01__00-00-00"
    for t in trial_ids:
        (run / t).mkdir(parents=True)
        (run / t / "config.json").write_text("{}")
        write_atif(run / t / "agent")
    return root / "job"


def test_build_breakdown_valid_rows_only(tmp_path: Path) -> None:
    index = index_trials([make_job(tmp_path, ["t1", "t2", "t3"])])
    rows = [row("t1"), row("t2"), row("t3", validity="invalid-infra"), row("gone")]
    block = build_activity_breakdown(rows, index)
    (cell,) = block["cells"]
    assert (cell["n_valid"], cell["n_traced"], cell["n_no_trial_dir"]) == (3, 2, 1)
    assert cell["mean_turns"] == 2
    assert cell["mean_calls"]["lib-read"] == 1
    assert cell["mean_calls"]["deploy"] == 1
    assert cell["mean_result_chars"]["lib-read"] == 500
    assert cell["mean_context_tokens"] == 2000
    assert cell["sources"] == {"atif": 2}


def test_build_breakdown_refuses_mixed_forms(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="scenario forms"):
        build_activity_breakdown([row("a"), row("b", form="brownfield")], {})


def test_index_trials_refuses_a_duplicate_id(tmp_path: Path) -> None:
    a = make_job(tmp_path / "x", ["t1"])
    b = make_job(tmp_path / "y", ["t1"])
    with pytest.raises(ValueError, match="found twice"):
        index_trials([a, b])


def test_render_has_one_row_per_cell(tmp_path: Path) -> None:
    index = index_trials([make_job(tmp_path, ["t1", "t2"])])
    block = build_activity_breakdown([row("t1"), row("t2", arm="awscdk")], index)
    lines: list[str] = []
    render_activity_breakdown(lines, "greenfield", block)
    text = "\n".join(lines)
    assert "### Activity breakdown (greenfield" in text
    assert "| awscdk | m | empty | medium | 1/1 |" in text
    assert "| hcl-raw | m | empty | medium | 1/1 |" in text


def test_empty_trace_summarizes_to_zero_calls() -> None:
    from metrics.activity_breakdown import summarize_traces

    s = summarize_traces([AgentTrace(source="atif")], "hcl-raw", RULES)
    assert s["mean_turns"] == 0
    assert s["mean_context_tokens"] is None
    assert all(v == 0 for v in s["mean_calls"].values())


def test_atif_result_is_what_the_model_received() -> None:
    from metrics.activity_breakdown import _atif_model_results

    step = {
        "observation": {"results": [{"source_call_id": "t1", "content": "abc\n\n[stdout]\nabc\n[metadata] {}"}]},
        "extra": {"tool_result_metadata": {"raw_tool_result": {"tool_use_id": "t1", "content": "abc"}}},
    }
    assert _atif_model_results(step) == {"t1": "abc"}
    del step["extra"]
    assert _atif_model_results(step) == {"t1": "abc\n\n[stdout]\nabc\n[metadata] {}"}


def test_a_served_configuration_is_part_of_the_cell() -> None:
    """Same key as metrics/tokens_to_green.py::row_model, so a breakdown cell
    lines up with the report cell of the same rows."""
    from metrics.tokens_to_green import cell_key

    row = {"arm": "awscdk", "model": "fam-35b:q8", "harness": "empty", "scenario_form": "greenfield"}
    q8 = {**row, "custom_endpoint": True, "endpoint_label": "server/q8/5x204800"}
    q4 = {**row, "custom_endpoint": True, "endpoint_label": "server/q4/5x204800"}
    assert _cell(row) == ("awscdk", "fam-35b:q8", "empty", "default")
    assert _cell(q8) == ("awscdk", "fam-35b:q8 @ server/q8/5x204800", "empty", "default")
    assert _cell(q8) != _cell(q4)
    for r in (row, q8, q4):
        assert _cell(r)[1] == cell_key(r)[2]
