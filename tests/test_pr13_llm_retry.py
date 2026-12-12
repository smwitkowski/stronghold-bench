import json
from decimal import Decimal
import sys
from types import SimpleNamespace as NS

import pytest

from env.opponents import LLMOpponent
from eval.league import BudgetMeter


def response(calls=(), tokens=0, reason="stop"):
    return NS(choices=[NS(finish_reason=reason, message=NS(content="", tool_calls=list(calls)))],
              usage=NS(prompt_tokens=0, completion_tokens=tokens))


def bot_for(create, **kwargs):
    return LLMOpponent("m", client=NS(chat=NS(completions=NS(create=create))), **kwargs)


@pytest.mark.parametrize("error_name", ["JSONDecodeError", "APIConnectionError", "InternalServerError", "RateLimitError"])
def test_retryable_errors_backoff_and_recover(monkeypatch, error_name):
    class FakeError(Exception): pass
    monkeypatch.setitem(sys.modules, "openai", NS(**{error_name: FakeError}))
    sleeps = []
    monkeypatch.setattr("time.sleep", sleeps.append)
    error = json.JSONDecodeError("bad", "", 0) if error_name == "JSONDecodeError" else FakeError("bad")
    attempts = []
    def create(**kwargs):
        attempts.append(1)
        if len(attempts) < 3:
            raise error
        return response(calls=[NS(id="e1", function=NS(name="end_turn", arguments="{}"))], reason="tool_calls")
    bot_for(create).step(NS(state=lambda: {}))
    assert len(attempts) == 3
    assert sleeps == [1, 2]


def test_exhausted_retry_retains_reservation_and_reraises(monkeypatch, tmp_path):
    monkeypatch.setitem(sys.modules, "openai", None)
    monkeypatch.setattr("time.sleep", lambda _: None)
    meter = BudgetMeter(tmp_path / "spend.jsonl", 1, {"m": [1, 1]})
    calls = []
    def create(**kwargs):
        calls.append(1)
        raise json.JSONDecodeError("bad", "", 0)
    with pytest.raises(json.JSONDecodeError):
        bot_for(create, meter=meter).step(NS(state=lambda: {}))
    assert len(calls) == 3
    assert meter.cost > 0
    assert sum(Decimal(json.loads(x)["charge"]) for x in meter.path.read_text().splitlines()) == meter.cost


def test_non_retryable_error_is_not_retried(monkeypatch):
    monkeypatch.setitem(sys.modules, "openai", NS())
    calls = []
    def create(**kwargs):
        calls.append(1)
        raise ValueError("other")
    with pytest.raises(ValueError, match="other"):
        bot_for(create).step(NS(state=lambda: {}))
    assert len(calls) == 1


@pytest.mark.parametrize("reason,tokens", [("stop", 10), ("length", 1)])
def test_truncated_malformed_call_recovers_in_next_round(reason, tokens):
    bad = NS(id="bad", function=NS(name="move", arguments="{"))
    good = NS(id="good", function=NS(name="end_turn", arguments="{}"))
    replies = iter([response([bad], tokens, reason), response([good], 1)])
    requests = []
    def create(**kwargs):
        requests.append(list(kwargs["messages"]))
        return next(replies)
    bot = bot_for(create, max_output_tokens=10)
    bot.step(NS(state=lambda: {}))
    assert len(requests) == 2
    assert "truncated" in requests[1][-1]["content"]
    assert bot.consecutive_malformed == 0


def test_token_limit_without_calls_retries():
    replies = iter([response(tokens=10), response()])
    requests = []
    def create(**kwargs):
        requests.append(1)
        return next(replies)
    bot_for(create, max_output_tokens=10).step(NS(state=lambda: {}))
    assert len(requests) == 2


def test_malformed_call_recovers_same_turn_with_parse_feedback():
    bad = NS(id="bad", function=NS(name="move", arguments="{"))
    good = NS(id="good", function=NS(name="end_turn", arguments="{}"))
    replies = iter([response([bad]), response([good])])
    requests = []
    def create(**kwargs):
        requests.append(list(kwargs["messages"]))
        return next(replies)
    bot = bot_for(create, max_requests=2)
    bot.consecutive_malformed = 1
    bot.step(NS(state=lambda: {}))
    assert len(requests) == 2
    feedback = requests[1][-1]
    assert feedback["role"] == "tool" and feedback["tool_call_id"] == "bad"
    assert json.loads(feedback["content"])["stage"] == "parse"
    assert bot.parse_refusals == 1
    assert bot.consecutive_malformed == 0


def test_malformed_rounds_are_bounded_and_count_as_one_turn():
    bad = NS(id="bad", function=NS(name="move", arguments="[]"))
    requests = []
    def create(**kwargs):
        requests.append(1)
        return response([bad])
    bot = bot_for(create, max_requests=2, max_consecutive_malformed=2)
    bot.step(NS(state=lambda: {}))
    assert len(requests) == 2
    assert bot.parse_refusals == 2
    assert bot.consecutive_malformed == 1
    with pytest.raises(ValueError, match="2 consecutive malformed"):
        bot.step(NS(state=lambda: {}))
    assert len(requests) == 4
