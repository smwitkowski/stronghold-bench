"""Offline checks for the relay's chat-to-prompt translation."""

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
