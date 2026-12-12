"""Offline request-boundary tests for proactive LLM history trimming."""

import json
from types import SimpleNamespace as NS
from unittest.mock import Mock

import pytest

from env.opponents import LLMOpponent


def game(tick):
    # Equal-sized observations make the bound depend on history, not the tick.
    return NS(state=lambda: {"tick": tick, "data": "x" * 32_000})


def opponent(system_prompt):
    requests = []
    meter = Mock()

    def create(*, messages, tools, **kwargs):
        # The opponent appends the response to this same list after dispatch.
        requests.append((list(messages), LLMOpponent._input_bound(bot, tools)))
        end = NS(name="end_turn", arguments="{}")
        call = NS(id=f"end-{len(requests)}", function=end)
        message = NS(content="", tool_calls=[call])
        return NS(choices=[NS(message=message, finish_reason="tool_calls")], usage=None)

    client = NS(chat=NS(completions=NS(create=create)))
    bot = LLMOpponent(
        "offline", client=client, meter=meter, system_prompt=system_prompt
    )
    return bot, requests, meter


def test_metered_request_measures_each_history_only_once(monkeypatch):
    bot, requests, meter = opponent("SYS")
    measure = Mock(wraps=bot._input_bound)
    monkeypatch.setattr(bot, "_input_bound", measure)

    bot.step(game(1))
    measure.assert_called_once()
    single_turn_bound = requests[0][1]
    bot.max_input_tokens = single_turn_bound
    measure.reset_mock()

    bot.step(game(2))
    # Measure the oversized history once, then the remaining turn once.
    assert measure.call_count == 2
    assert requests[1][1] == single_turn_bound
    assert meter.reserve.call_args.args[1] == int(single_turn_bound * 1.5)


def test_context_retry_reserves_against_the_shortened_history():
    bot, requests, meter = opponent("SYS")
    bot.step(game(1))
    create = bot.client.chat.completions.create

    class BadRequestError(Exception):
        pass

    def reject_long_history(**kwargs):
        if len(kwargs["messages"]) > 2:
            raise BadRequestError("maximum context length")
        return create(**kwargs)

    bot.client.chat.completions.create = reject_long_history
    bot.step(game(2))
    first, rejected, retried = meter.reserve.call_args_list
    assert rejected.args[1] > first.args[1]
    assert retried.args[1] == first.args[1] == int(requests[1][1] * 1.5)


@pytest.mark.parametrize("system_prompt", ["SYS", ""])
def test_input_pressure_drops_whole_turns_before_reserving(system_prompt):
    bot, requests, meter = opponent(system_prompt)
    for tick in (1, 2, 3):
        bot.step(game(tick))

    # Three observations fit exactly, but only two fit the 75% trim target.
    bot.max_input_tokens = requests[2][1]
    assert requests[1][1] <= bot.max_input_tokens * 0.75
    bot.step(game(4))

    messages, bound = requests[3]
    if system_prompt:
        assert messages[0] == {"role": "system", "content": system_prompt}
        messages = messages[1:]
    assert [m["role"] for m in messages] == ["user", "assistant", "tool", "user"]
    previous, assistant, result, current = messages
    assert json.loads(previous["content"])["state"]["tick"] == 3
    assert assistant["tool_calls"][0]["id"] == result["tool_call_id"] == "end-3"
    assert json.loads(current["content"])["state"]["tick"] == 4
    assert bound == requests[1][1]
    assert meter.reserve.call_count == len(requests) == 4
    assert meter.reserve.call_args == meter.reserve.call_args_list[1]

    # Growing back to the exact budget must not trigger another eviction.
    bot.step(game(5))
    assert requests[4][1] == bot.max_input_tokens


@pytest.mark.parametrize("system_prompt", ["SYS", ""])
def test_multi_turn_trim_measures_retained_content_once(monkeypatch, system_prompt):
    bot, _, _ = opponent(system_prompt)
    prefix = list(bot.messages)
    tools = [{"name": "測定"}]
    retained = [
        {"role": "user", "content": "keep" * 300},
        {"role": "assistant", "content": None, "tool_calls": [{"id": "a"}]},
        {"role": "tool", "content": "✓", "tool_call_id": "a"},
        {"role": "user", "content": "latest observation"},
    ]
    bot.messages = prefix + retained
    expected = bot._input_bound(tools)
    # Exactly reach the 75% target after evicting three differently sized turns.
    bot.max_input_tokens = (4 * expected + 2) // 3
    discarded = [
        {"role": "user", "content": '地図\n"' * 500},
        {"role": "assistant", "content": "🌊"},
        {"role": "user", "content": "\\" * 600},
        {"role": "user", "content": "last eviction"},
    ]
    bot.messages = prefix + discarded + retained
    dumps = Mock(wraps=json.dumps)
    monkeypatch.setattr(json, "dumps", dumps)

    assert bot._trim_to_budget(tools) == expected
    assert bot.messages == prefix + retained
    payloads = [call.args[0] for call in dumps.call_args_list]
    assert sum(retained[-1] in (p["messages"] if isinstance(p, dict) else p) for p in payloads) == 1


def test_oversized_latest_observation_is_rejected_before_reserve_or_dispatch():
    bot, requests, meter = opponent("SYS")
    bot.step(game(1))
    _, single_turn_bound = requests[0]
    bot.max_input_tokens = single_turn_bound - 1

    with pytest.raises(ValueError, match="input token bound"):
        bot.step(game(2))

    assert len(requests) == meter.reserve.call_count == 1
    assert [m["role"] for m in bot.messages] == ["system", "user"]
    assert json.loads(bot.messages[-1]["content"])["state"]["tick"] == 2
