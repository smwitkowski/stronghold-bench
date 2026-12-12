import json
from types import SimpleNamespace as NS

import pytest
from crusader import CrusaderError

from bridge import view
from bridge.referee import MatchReferee
from env.opponents import LLMOpponent


class Game:
    tick = 0
    budget = 100

    def __init__(self):
        self.events = []

    def state(self, *, player):
        return {}

    def match_result(self):
        return None

    def flush_deferred_effects(self):
        pass

    def advance_observed(self, ticks, observe):
        self.tick += ticks
        observe()


def test_turn_events_share_redacted_log_cursor(tmp_path):
    game = Game()
    ref = MatchReferee(game, {"ai_seat": 2, "slice_ticks": 1}, 1, b"key", tmp_path)
    log = ref.log
    assert log is not None
    try:
        game.events.extend([
            {"type": "month_end", "tick": 1, "player": 1, "month": 2,
             "enemy_army": 99, "enemy_buildings": 88, "enemy_lords_alive": 1, "game_score": 42},
            {"type": "match_alert", "tick": 1, "player": 1, "text": "Own lord damaged", "secret": 7},
            {"type": "lord_died", "tick": 1, "player": 2},
            {"type": "unknown", "tick": 1, "player": 1, "secret": 7},
        ])
        turn = ref.call(1, "end_turn", {})
        events = turn["events"]
        assert len(events) == 2
        assert events[0] == {"seq": events[0]["seq"], "type": "month_end", "tick": 1, "player": 1, "month": 2}
        assert events[1] == {"seq": events[1]["seq"], "type": "match_alert", "tick": 1, "player": 1, "text": "Own lord damaged"}
        assert events[0]["seq"] < events[1]["seq"]
        assert ref.call(1, "events", {})["events"] == events
        assert ref.call(1, "events", {"since": events[-1]["seq"]})["events"] == []
    finally:
        log.close()


def test_referee_cursor_stops_after_one_extra_visible_event(tmp_path, monkeypatch):
    ref = MatchReferee(Game(), {"ai_seat": 2}, 1, b"key", tmp_path)
    log = ref.log
    assert log is not None
    try:
        cursor = log.write("event", player=1, type="month_end")["seq"]
        log.write("input", player=1, cmd="state")  # gap in the event sequence
        first = log.write("event", player=1, type="match_alert", text="first", private=7)["seq"]
        log.write("event", player=2, type="lord_died")
        log.write("event", player=1, type="unknown")
        second = log.write("event", player=1, type="month_end")["seq"]
        last = log.write("event", player=1, type="granary_empty")["seq"]

        visited = []
        redact = view.redact_event

        def record(event, player):
            visited.append(event["seq"])
            return redact(event, player)

        monkeypatch.setattr(view, "redact_event", record)
        page = ref.call(1, "events", {"since": cursor, "limit": 1})
        assert page == {"events": [{"seq": first, "player": 1, "type": "match_alert", "text": "first"}],
                        "next_since": first, "has_more": True}
        assert visited[0] == first and visited[-1] == second
        tail = ref.call(1, "events", {"since": page["next_since"], "limit": 2})
        assert [e["seq"] for e in tail["events"]] == [second, last]
        assert tail["next_since"] == last and not tail["has_more"]
    finally:
        log.close()


@pytest.mark.parametrize("interrupt", [False, True], ids=["uninterrupted", "failed-second-page"])
def test_llm_prompt_resumes_private_events_after_turn_feedback(tmp_path, interrupt):
    game = Game()
    ref = MatchReferee(game, {"ai_seat": 2, "slice_ticks": 1}, 1, b"key", tmp_path)
    log = ref.log
    assert log is not None
    cursors = []
    observations = []

    def read(name, **args):
        assert name == "events"
        cursors.append(args["since"])
        if interrupt and len(cursors) == 2:
            raise CrusaderError("event read failed")
        return ref.call(1, name, args)

    def create(*, messages, **kwargs):
        observations.append(json.loads(messages[-1]["content"]))
        call = NS(id=str(len(observations)), function=NS(name="end_turn", arguments="{}"))
        choice = NS(finish_reason="tool_calls", message=NS(content=None, tool_calls=[call]))
        return NS(choices=[choice], usage=None)

    try:
        bot = LLMOpponent("test", player=1, client=NS(chat=NS(completions=NS(create=create))))
        client = NS(state=lambda: game.state(player=1), _call=read)
        game.events.append({"player": 1, "type": "month_end", "month": 2, "private": 7})
        turn = ref.call(1, "end_turn", {})
        bot.resolved(turn)
        start = turn["events"][0]["seq"]

        # A backlog larger than one prompt page, with gaps hidden from this seat.
        expected = []
        for i in range(21):
            log.write("event", player=2, type="match_alert", text="opponent only")
            seq = log.write("event", player=1, type="match_alert", text=str(i), private=7)["seq"]
            expected.append({"seq": seq, "player": 1, "type": "match_alert", "text": str(i)})

        for _ in range(4 if interrupt else 3):
            bot.step(client)
            bot.resolved(ref.call(1, "end_turn", {}))

        boundary = expected[19]["seq"]
        last = expected[-1]["seq"]
        assert cursors == ([start, boundary, boundary, last] if interrupt else [start, boundary, last])
        assert observations[0]["last_turn_events"] == [
            {"seq": start, "player": 1, "type": "month_end", "month": 2}
        ]
        assert all(obs["last_turn_events"] == [] for obs in observations[1:])
        if interrupt:
            assert "recent_events" not in observations[1]
        assert [obs["recent_events"] for obs in observations if "recent_events" in obs] == [
            {"events": expected[:20], "next_since": boundary, "has_more": True},
            {"events": expected[20:], "next_since": last, "has_more": False},
            {"events": [], "next_since": last, "has_more": False},
        ]
    finally:
        log.close()
