import json
from types import SimpleNamespace

import pytest

from env.opponents import LLMOpponent


def test_llm_cursor_and_resolved_context():
    requests = []
    class Game:
        def state(self): return {}
        def _call(self, name, **kwargs):
            requests.append(kwargs["since"])
            return {"events": [{"seq": 4}], "next_since": 4}
    class Completion:
        def create(self, **kwargs):
            self.messages = list(kwargs["messages"])
            return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(tool_calls=[SimpleNamespace(id="e1", function=SimpleNamespace(name="end_turn", arguments="{}"))], content=""), finish_reason="tool_calls")], usage=None)
    completion = Completion()
    bot = LLMOpponent("fake", client=SimpleNamespace(chat=SimpleNamespace(completions=completion)))
    assert (bot.max_output_tokens, bot.max_messages, bot.trim_to_messages) == (12288, 48, 24)
    bot.resolved({"events": [{"type": "match_alert"}], "ticks_run": 37})
    bot.step(Game())
    obs = json.loads(completion.messages[-1]["content"])
    assert obs["last_turn_ticks_run"] == 37
    assert obs["last_turn_events"] == [{"type": "match_alert"}]
    bot.step(Game())
    assert requests == [0, 4]


@pytest.mark.parametrize("calls", [[], [SimpleNamespace(id="x", function=SimpleNamespace(name="move", arguments="{"))]])
def test_truncated_response_not_silent(calls, capsys):
    completion = SimpleNamespace(create=lambda **kwargs: SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(tool_calls=calls, content=""), finish_reason="length")], usage=None))
    bot = LLMOpponent("fake", client=SimpleNamespace(chat=SimpleNamespace(completions=completion)))
    bot.step(SimpleNamespace(state=lambda: {}))
    assert "truncated" in capsys.readouterr().out
    if calls:
        assert "truncated" in bot.messages[-1]["content"]


def test_cpu_alerts_do_not_stop_slice_and_are_deduplicated():
    from bridge.referee import MatchReferee
    import threading
    class Game:
        pid = 1
        tick = 0
        budget = None
        def __init__(self): self.events = []
        def flush_deferred_effects(self): pass
        def advance_observed(self, ticks, observe):
            for _ in range(ticks):
                self.tick += 1
                if observe(): break
        def state(self, player): return {}
    ref = MatchReferee.__new__(MatchReferee)
    ref.game = Game()
    ref.ai_seat = 2
    ref.slice = 0
    ref.slice_ticks = 4
    ref.admission = "by-slice"
    ref._new_slice_admission()
    ref.alert_min_ticks = 1
    ref.hints = {1: 4, 2: 4}
    ref.queues = {1: [], 2: []}
    ref.results = {}
    ref.over = None
    ref.condition = threading.Condition()
    ref.log = SimpleNamespace(write=lambda *args, **kwargs: None)
    ref._observation = lambda player: player
    ref.keeps = {1: (0, 0), 2: (100, 0)}
    ref._alerts = lambda before, after, **kwargs: ["same"] if after == 2 else []
    ref._result = lambda: None
    ref._flush_events = lambda: list(ref.game.events)
    ref._reset_seen_regions = lambda: None
    with ref.condition: ref._resolve()
    assert ref.game.tick == 4
    assert [e["text"] for e in ref.game.events] == ["same"]


def test_scenario_filters_tools():
    completion = SimpleNamespace()
    def create(**kwargs):
        completion.tools = kwargs["tools"]
        return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(tool_calls=[], content=""), finish_reason="stop")], usage=None)
    completion.create = create
    bot = LLMOpponent("fake", client=SimpleNamespace(chat=SimpleNamespace(completions=completion)), scenario={"allowed_commands": []})
    bot.step(SimpleNamespace(state=lambda: {}))
    names = {tool["function"]["name"] for tool in completion.tools}
    assert "build" not in names
    assert "end_turn" in names
