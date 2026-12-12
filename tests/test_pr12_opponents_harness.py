import json
from types import SimpleNamespace as NS
from env.opponents import LLMOpponent
from eval import cpu_ladder, league


def test_truncation_retry_transcript_and_event_cursor(tmp_path):
    replies = [NS(choices=[NS(finish_reason="length", message=NS(content="thinking", tool_calls=[], reasoning_content="reason"))], usage=NS(prompt_tokens=10, completion_tokens=5, prompt_tokens_details=NS(cached_tokens=3))), NS(choices=[NS(finish_reason="stop", message=NS(content="done", tool_calls=[]))], usage=None)]
    seen = []
    def create(**kwargs):
        seen.append(list(kwargs["messages"]))
        return replies.pop(0)
    client = NS(chat=NS(completions=NS(create=create)))
    bot = LLMOpponent("test", client=client, transcript_path=tmp_path / "messages.jsonl")
    class Game:
        def state(self): return {}
        def _call(self, name, **kwargs):
            assert name == "events"
            assert kwargs["since"] == 7
            return {"events": []}
    bot.resolved({"events": [{"seq": 7}]})
    bot.step(Game())
    assert len(seen) == 2
    assert "emit your tool calls concisely" in seen[1][-1]["content"]
    rows = [json.loads(line) for line in (tmp_path / "messages.jsonl").read_text().splitlines()]
    assert [r["round"] for r in rows] == [1, 2]
    assert rows[0]["reasoning"] == "reason"
    assert rows[0]["cached_tokens"] == 3


def test_token_estimate_and_defaults():
    bot = LLMOpponent("test", client=object())
    payload = json.dumps({"messages": bot.messages, "tools": []}, ensure_ascii=False).encode()
    assert bot._input_bound([]) == (len(payload) * 11) // 20 + 4096 + 24 * len(bot.messages)
    assert bot.max_output_tokens == 12288
    assert league.run_league.__kwdefaults__["max_output_tokens"] == 12288
    assert league.run_match.__kwdefaults__["max_output_tokens"] == 12288


def test_meter_reserves_conservative_bound_and_tool_round(tmp_path):
    calls = [NS(id="1", function=NS(name="end_turn", arguments="{}"))]
    response = NS(choices=[NS(finish_reason="tool_calls", message=NS(content=None, tool_calls=calls))], usage=None)
    client = NS(chat=NS(completions=NS(create=lambda **kwargs: response)))
    class Meter:
        def reserve(self, model, input_tokens, output_tokens):
            self.input_tokens = input_tokens
    meter = Meter()
    bot = LLMOpponent("test", client=client, meter=meter, transcript_path=tmp_path / "messages.jsonl")
    bot.step(NS(state=lambda: {}))
    result = json.loads(bot.messages[-1]["content"])
    assert result["round"] == "1/6"
    row = json.loads((tmp_path / "messages.jsonl").read_text())
    assert row["tool_results"][0]["result"]["round"] == "1/6"
    assert meter.input_tokens > bot._input_bound([])


def test_event_cursor_is_exclusive_without_gaps_or_duplicates():
    bot = LLMOpponent("test", client=object())
    events = [{"seq": 1}, {"seq": 2}, {"seq": 3}]
    class Game:
        def _call(self, name, **kwargs):
            page = [item for item in events if item["seq"] > kwargs["since"]]
            return {"events": page, "next_since": page[-1]["seq"] if page else kwargs["since"]}
    game = Game()
    bot.resolved({"events": [events[0]]})
    assert [e["seq"] for e in bot._fetch_recent_events(game)["events"]] == [2, 3]
    assert bot._fetch_recent_events(game)["events"] == []
    events.append({"seq": 4})
    assert [e["seq"] for e in bot._fetch_recent_events(game)["events"]] == [4]
