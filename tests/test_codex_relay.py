"""Offline checks for relay prompt translation and CLI responses."""

import json
from pathlib import Path
from subprocess import CompletedProcess

import pytest

from eval import codex_relay as relay
from eval.codex_relay import message, prompt


def test_wrapped_and_flat_tools_keep_order_and_compact_schema():
    tools = [
        {"function": {"name": "inspect", "description": "Look", "parameters": {"type": "object"}}},
        {"name": "wait"},
    ]
    assert prompt({"tools": tools}).endswith(
        '## Tools\n- inspect: Look parameters: {"type":"object"}\n'
        "- wait:  parameters: {}\n\n## Conversation\n"
    )


def test_multiple_calls_round_trip_with_results_in_reply_order():
    assistant = message([
        {"name": "inspect", "arguments": '{"x": 1}'},
        {"name": "wait", "arguments": ""},
    ])
    history = [
        {"role": "user", "content": "start"},
        assistant,
        {"role": "tool", "tool_call_id": "call_1", "content": "ok"},
        {"role": "tool", "tool_call_id": "call_0", "content": "ready"},
    ]
    assert prompt({"messages": history}).endswith(
        "[user] start\n"
        '[assistant called] call_0: inspect({"x": 1}); call_1: wait({})\n'
        "[tool result call_1] ok\n[tool result call_0] ready"
    )


def test_no_calls_preserves_assistant_text():
    history = [message([]), {"role": "assistant", "tool_calls": [], "content": "done"}]
    assert prompt({"tools": None, "messages": history}).endswith(
        "[assistant] (no tool calls)\n[assistant] done"
    )


@pytest.mark.parametrize("model, requested, served, reported", [
    ("codex/alias", "alias", "actual", "actual"),
    ("codex/alias", "alias", None, "alias"),
    ("codex", None, "default", "default"),
    ("codex", None, None, None),
])
def test_cli_model_attribution_and_usage(monkeypatch, recwarn, model, requested, served, reported):
    def fake_exec(cmd, **kwargs):
        if requested is None:
            assert "-m" not in cmd
        else:
            assert cmd[cmd.index("-m") + 1] == requested
        output = Path(cmd[cmd.index("-o") + 1])
        output.write_text(json.dumps({"calls": [{"name": "wait", "arguments": "{}"}]}))
        header = f"model: {served}\nreasoning effort: high\n" if served else ""
        usage = "tokens used\n12,345\n" if requested else ""
        return CompletedProcess(cmd, 0, stdout=usage, stderr=header)

    monkeypatch.setattr(relay.subprocess, "run", fake_exec)
    monkeypatch.setattr(relay, "CLI_VERSION", "codex 1.0")
    monkeypatch.setattr(relay, "CONFIG_REASONING", "medium")
    result = relay.run_codex({"model": model})
    assert not [w.message for w in recwarn if w.category is ResourceWarning and "out.json" in str(w.message)]

    assert result["model"] == reported
    assert result["codex"] == {
        "cli_version": "codex 1.0",
        "requested_model": requested,
        "requested_reasoning": None,
        "config_reasoning": "medium",
        "served_model": served,
        "served_reasoning": "high" if served else None,
    }
    assert result["provider"] == "codex-subscription"
    assert result["usage"] == {
        "cost": 0, "prompt_tokens": 12345 if requested else None, "completion_tokens": None,
    }
    calls = result["choices"][0]["message"]["tool_calls"]
    assert calls[0]["function"] == {"name": "wait", "arguments": "{}"}
