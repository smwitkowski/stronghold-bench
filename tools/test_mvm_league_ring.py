"""Offline result-shape tests; no game or container is started."""
import unittest
from unittest.mock import patch
from types import SimpleNamespace

import mvm_league


class LeagueRingTest(unittest.TestCase):
    def test_siege_seat_counters(self):
        outcome = {"winner": 1, "reason": "test"}
        class Bot:
            accepted = refused = 0
            effective = execution_refused = {}
            def __init__(self, siege):
                if siege:
                    self.engines, self.engines_fired = 3, 2
            def step(self, player): pass
            def resolved(self, result): pass
        launcher = SimpleNamespace(start=lambda *args: ("url", {}, "handle"),
                                   log=lambda handle: [], stop=lambda handle: None)
        row = {"p1": "siege", "p2": "rush", "scenario": "test", "seed": 1, "match_id": "test"}
        bots = {1: Bot(True), 2: Bot(False)}
        with patch.object(mvm_league, "_players", return_value={1: None, 2: None}), \
             patch.object(mvm_league, "make_bot", side_effect=lambda name, seat: bots[seat]), \
             patch.object(mvm_league, "_end", return_value={1: {"match_over": outcome}, 2: {"match_over": outcome}}), \
             patch.object(mvm_league.mvm_replay, "verify"), \
             patch.object(mvm_league.mvm_replay, "slices", return_value=[{"match_over": outcome, "ticks_run": 1}]):
            result, _ = mvm_league.play_match(row, launcher, "key", {})
        self.assertTrue(mvm_league.known_policy("siege"))
        self.assertEqual(result["orders"]["1"]["engines"], 3)
        self.assertEqual(result["orders"]["1"]["engines_fired"], 2)
        self.assertNotIn("engines", result["orders"]["2"])

    def test_castle2_seats_are_aggregated(self):
        outcome = {"winner": 1, "reason": "test"}
        class Bot:
            accepted = refused = 0
            effective = execution_refused = {}
            def __init__(self, name, closed):
                if name == "castle2":
                    self.walls = self.towers = self.gatehouses = 1
                    self.ring_closed = closed
            def step(self, player): pass
            def resolved(self, result): pass
        launcher = SimpleNamespace(start=lambda *args: ("url", {}, "handle"),
                                   log=lambda handle: [], stop=lambda handle: None)
        cases = [("castle2", "rush", True, False, True),
                 ("rush", "castle2", False, False, False),
                 ("castle2", "castle2", True, False, False),
                 ("castle2", "castle2", True, True, True),
                 ("rush", "rush", False, False, None)]
        for p1, p2, closed1, closed2, expected in cases:
            with self.subTest(p1=p1, p2=p2, closed1=closed1, closed2=closed2):
                row = {"p1": p1, "p2": p2, "scenario": "test", "seed": 1, "match_id": "test"}
                bots = {1: Bot(p1, closed1), 2: Bot(p2, closed2)}
                with patch.object(mvm_league, "_players", return_value={1: None, 2: None}), \
                     patch.object(mvm_league, "make_bot", side_effect=lambda name, seat: bots[seat]), \
                     patch.object(mvm_league, "_end", return_value={1: {"match_over": outcome}, 2: {"match_over": outcome}}), \
                     patch.object(mvm_league.mvm_replay, "verify"), \
                     patch.object(mvm_league.mvm_replay, "slices", return_value=[{"match_over": outcome, "ticks_run": 1}]):
                    result, _ = mvm_league.play_match(row, launcher, "key", {})
                self.assertIs(result["ring_closed"], expected)
                for seat, name, closed in ((1, p1, closed1), (2, p2, closed2)):
                    if name == "castle2":
                        self.assertIs(result["orders"][str(seat)]["ring_closed"], closed)


if __name__ == "__main__":
    unittest.main()
