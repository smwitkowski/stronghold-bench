"""Offline checks for rolling prompt cache markers on outgoing LLM requests."""

import json
from copy import deepcopy
from types import SimpleNamespace as NS

import pytest

from env.opponents import NOTE_TOOL, LLMOpponent


def response(*names):
    calls = []
    for i, name in enumerate(names):
        call_id = f"{name}-{len(names)}-{i}"
        args = {"text": call_id} if name == "note" else {}
        calls.append(NS(id=call_id, function=NS(name=name, arguments=json.dumps(args))))
    message = NS(content="", tool_calls=calls)
    return NS(choices=[NS(message=message, finish_reason="tool_calls")], usage=None)


def opponent(model, system_prompt, *results):
    replies = iter(results)
    sent = []

    def create(*, messages, tools, **kwargs):
        sent.append(deepcopy(messages))
        assert [t["function"]["name"] for t in tools if "cache_control" in t] == ["note"]
        assert tools[-1] == {**NOTE_TOOL, "cache_control": {"type": "ephemeral"}}
        result = next(replies)
        if isinstance(result, Exception):
            raise result
        return result

    client = NS(chat=NS(completions=NS(create=create)))
    return LLMOpponent(model, client=client, system_prompt=system_prompt), sent


def assert_markers(messages, history, marked):
    # Removing the request-only wrappers must recover the exact plain history.
    expected = deepcopy(history)
    for i in marked:
        text = expected[i]["content"]
        expected[i]["content"] = [{"type": "text", "text": text, "cache_control": {"type": "ephemeral"}}]
    assert messages == expected


@pytest.mark.parametrize("system_prompt", ["play", ""])
def test_marker_moves_to_latest_stable_tool_result(system_prompt):
    bot, sent = opponent(
        "google/gemini-offline", system_prompt,
        response("note"), response("note", "note"), response("end_turn"),
    )
    bot.step(NS(state=lambda: {"tick": 1}))

    first, single, batch = sent
    system = [0] if system_prompt else []
    user = len(system)
    assert_markers(first, bot.messages[:user + 1], system)
    # Skip the assistant and final tool result, so only the user is stable.
    assert_markers(single, bot.messages[:user + 3], [*system, user])
    # In a batch the penultimate result is now stable, replacing the user marker.
    assert batch[-2]["tool_call_id"] == "note-2-0"
    assert_markers(batch, bot.messages[:user + 6], [*system, -2])
    assert all(isinstance(m["content"], str) for m in bot.messages)
    assert "cache_control" not in NOTE_TOOL


def test_context_retry_drops_evicted_tool_marker_and_preserves_new_observation():
    class ContextError(Exception):
        status_code = 400

    bot, sent = opponent(
        "anthropic/claude-offline", "play",
        response("end_turn"), ContextError("context length exceeded"), response("end_turn"),
    )
    bot.step(NS(state=lambda: {"tick": 1}))
    previous = deepcopy(bot.messages)
    bot.step(NS(state=lambda: {"tick": 2}))

    _, rejected, retried = sent
    current = bot.messages[1]
    assert json.loads(current["content"])["state"]["tick"] == 2
    assert previous[-1]["role"] == "tool"
    assert_markers(rejected, [*previous, current], [0, -2])
    assert_markers(retried, [previous[0], current], [0])
    assert all(isinstance(m["content"], str) for m in bot.messages)
