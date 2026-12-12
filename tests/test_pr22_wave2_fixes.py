"""Regression tests for PR #22 pre-Wave-2 consensus harness & Modal fixes."""
from __future__ import annotations

import json
from types import SimpleNamespace
from unittest.mock import patch

import pytest

from env.opponents import LLMOpponent
from eval.league import BudgetMeter


class _DummyGame:
    def state(self):
        return {"tick": 100, "gold": 500, "units": []}

    def _call(self, name, **kwargs):
        return {"ok": True, "cmd": name, "args": kwargs}


def _make_response(content="", tool_calls=None, finish_reason="stop",
                   prompt_tokens=100, completion_tokens=20, reasoning=None,
                   reasoning_content=None):
    msg = SimpleNamespace(content=content, tool_calls=tool_calls, model_extra={})
    if reasoning is not None:
        msg.reasoning = reasoning
    if reasoning_content is not None:
        msg.reasoning_content = reasoning_content
    choice = SimpleNamespace(message=msg, finish_reason=finish_reason)
    usage = SimpleNamespace(
        prompt_tokens=prompt_tokens,
        completion_tokens=completion_tokens,
        cost=None,
        prompt_tokens_details=None,
        model_extra={},
    )
    return SimpleNamespace(id="gen-1", choices=[choice], usage=usage)


def _end_turn_call(call_id="c1"):
    return SimpleNamespace(
        id=call_id,
        function=SimpleNamespace(name="end_turn", arguments="{}"),
    )


def test_defaults_and_tighter_input_bound():
    opp = LLMOpponent("test-model", client=SimpleNamespace())
    assert opp.max_messages == 48
    assert opp.trim_to_messages == 24
    assert opp.max_input_tokens == 114688
    assert opp.timeout == 180.0

    tools = [{"type": "function", "function": {"name": "end_turn", "parameters": {}}}]
    payload = json.dumps({"messages": opp.messages, "tools": tools}, ensure_ascii=False).encode("utf-8")
    expected = (len(payload) * 11) // 20 + 4096 + 24 * (len(opp.messages) + len(tools))
    assert opp._input_bound(tools) == expected


def test_context_length_bad_request_trims_and_retries_once(tmp_path):
    class BadRequestError(Exception):
        status_code = 400

    seen_lengths = []

    class _Client:
        def __init__(self):
            self.chat = SimpleNamespace(completions=SimpleNamespace(create=self.create))
            self.calls = 0

        def create(self, **kwargs):
            self.calls += 1
            seen_lengths.append(len(kwargs["messages"]))
            if self.calls == 1:
                raise BadRequestError("This model's maximum context length is 131072 tokens.")
            return _make_response(content="done", tool_calls=[_end_turn_call()], finish_reason="tool_calls")

    client = _Client()
    meter = BudgetMeter(tmp_path / "spend.jsonl", budget=10.0, prices={"m": [1.0, 2.0]})
    opp = LLMOpponent("m", client=client, meter=meter)
    # Seed 4 prior turns so aggressive trim has history to drop.
    for i in range(4):
        opp.messages.append({"role": "user", "content": f"turn {i} " + ("x" * 200)})
        opp.messages.append({"role": "assistant", "content": f"ack {i}"})

    opp.step(_DummyGame())
    assert client.calls == 2
    assert seen_lengths[1] < seen_lengths[0]
    # Meter settled the failed 400 at $0 and recorded the successful retry cleanly.
    usage_rows = [json.loads(l) for l in (tmp_path / "usage.jsonl").read_text().splitlines() if l.strip()]
    assert len(usage_rows) == 2
    assert float(usage_rows[0]["charge"]) == 0.0
    assert usage_rows[1]["prompt_tokens"] == 100


def test_round1_no_tool_call_nudges_once_instead_of_silent_drop():
    seen_roles = []

    class _Client:
        def __init__(self):
            self.chat = SimpleNamespace(completions=SimpleNamespace(create=self.create))
            self.calls = 0

        def create(self, **kwargs):
            self.calls += 1
            seen_roles.append([m["role"] for m in kwargs["messages"]])
            if self.calls == 1:
                return _make_response(content='{"name": "build"}', tool_calls=[], finish_reason="stop")
            return _make_response(content="ok", tool_calls=[_end_turn_call()], finish_reason="tool_calls")

    client = _Client()
    opp = LLMOpponent("m", client=client)
    opp.step(_DummyGame())
    assert client.calls == 2
    # Never consecutive user messages; assistant message precedes nudge user message.
    assert seen_roles[1][-2:] == ["assistant", "user"]
    assert "No tool call was parsed" in opp.messages[-3]["content"] or any(
        "No tool call was parsed" in str(m.get("content", "")) for m in opp.messages
    )


def test_truncation_nudge_never_sends_consecutive_user_messages():
    seen_roles = []

    class _Client:
        def __init__(self):
            self.chat = SimpleNamespace(completions=SimpleNamespace(create=self.create))
            self.calls = 0

        def create(self, **kwargs):
            self.calls += 1
            seen_roles.append([m["role"] for m in kwargs["messages"]])
            if self.calls == 1:
                # Empty content because <think> consumed max_completion_tokens
                return _make_response(content="", tool_calls=[], finish_reason="length")
            return _make_response(content="ok", tool_calls=[_end_turn_call()], finish_reason="tool_calls")

    client = _Client()
    opp = LLMOpponent("m", client=client)
    opp.step(_DummyGame())
    assert client.calls == 2
    roles = seen_roles[1]
    for a, b in zip(roles, roles[1:]):
        assert not (a == "user" and b == "user"), f"consecutive user roles: {roles}"


def test_transcript_preserves_empty_reasoning_vs_null(tmp_path):
    tp = tmp_path / "t.messages.jsonl"
    responses = [
        _make_response(content="a", tool_calls=[_end_turn_call("c1")], finish_reason="tool_calls", reasoning=""),
        _make_response(content="b", tool_calls=[_end_turn_call("c2")], finish_reason="tool_calls", reasoning=None),
    ]

    class _Client:
        def __init__(self):
            self.chat = SimpleNamespace(completions=SimpleNamespace(create=self.create))
            self.idx = 0

        def create(self, **kwargs):
            r = responses[self.idx]
            self.idx += 1
            return r

    opp = LLMOpponent("m", client=_Client(), transcript_path=tp)
    opp.step(_DummyGame())
    opp.step(_DummyGame())
    rows = [json.loads(l) for l in tp.read_text().splitlines() if l.strip()]
    assert rows[0]["reasoning"] == ""
    assert rows[1]["reasoning"] is None


def test_api_timeout_does_not_retry_while_connection_error_does():
    import openai

    timeout_calls = 0

    class _TimeoutClient:
        def __init__(self):
            self.chat = SimpleNamespace(completions=SimpleNamespace(create=self.create))

        def create(self, **kwargs):
            nonlocal timeout_calls
            timeout_calls += 1
            raise openai.APITimeoutError(request=None)

    opp = LLMOpponent("m", client=_TimeoutClient())
    with pytest.raises(openai.APITimeoutError):
        opp.step(_DummyGame())
    assert timeout_calls == 1

    conn_calls = 0

    class _ConnClient:
        def __init__(self):
            self.chat = SimpleNamespace(completions=SimpleNamespace(create=self.create))

        def create(self, **kwargs):
            nonlocal conn_calls
            conn_calls += 1
            if conn_calls < 3:
                raise openai.APIConnectionError(request=None)
            return _make_response(content="ok", tool_calls=[_end_turn_call()], finish_reason="tool_calls")

    opp2 = LLMOpponent("m", client=_ConnClient())
    with patch("time.sleep"):
        opp2.step(_DummyGame())
    assert conn_calls == 3


def test_cli_flags_passthrough_cpu_ladder_and_league(tmp_path):
    from eval import cpu_ladder, league

    captured = {}

    def _fake_run_league(rows, output, runner, **kwargs):
        captured.update(kwargs)

    with patch("eval.league.run_league", side_effect=_fake_run_league):
        cpu_ladder.main([
            "--players", "rush", "--lords", "rat", "--seeds", "1",
            "--run", "--output", str(tmp_path),
            "--max-input-tokens", "98304", "--timeout", "240",
        ])
    assert captured["max_input_tokens"] == 98304
    assert captured["timeout"] == 240.0

    captured.clear()
    with patch("eval.league.run_league", side_effect=_fake_run_league):
        league.main([
            "--players", "rush", "rat", "--seeds", "1",
            "--output", str(tmp_path),
            "--max-input-tokens", "100000", "--timeout", "150",
        ])
    assert captured["max_input_tokens"] == 100000
    assert captured["timeout"] == 150.0
