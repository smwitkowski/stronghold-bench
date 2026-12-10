from bridge.referee import MatchReferee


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
        ref.log.close()
