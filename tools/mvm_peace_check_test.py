"""Offline tests for peace-check evidence boundaries."""
import io
import unittest
from contextlib import redirect_stdout
from unittest.mock import patch

import mvm_peace_check as check


class PeaceCheckTest(unittest.TestCase):
    def test_reference_hash_is_bot_hash(self):
        with patch.object(check.mvm_llm_bot, "scenario_reference", side_effect=[
                "During peace, `peace_ticks_left`. At the tick cap, the match is a draw.", "v4"]):
            out = io.StringIO()
            with redirect_stdout(out):
                check.reference()
        self.assertEqual(out.getvalue(), "REFERENCE peace=True draw=True\nV4-REFERENCE-VERSION 8e38a1ea5c68\n")

    def test_slice_start_and_execution_counts(self):
        entries = [
            {"kind": "command", "slice": 0, "player": 1, "cmd": "attack", "result": {"ok": False}},
            {"kind": "slice", "slice": 0, "ticks_run": 4800, "fingerprint": "x", "match_over": None},
            {"kind": "command", "slice": 1, "player": 1, "cmd": "attack", "result": {"ok": True}},
            {"kind": "slice", "slice": 1, "ticks_run": 1, "fingerprint": "x", "match_over": {"reason": "tick cap"}},
        ]
        self.assertEqual(check.counts(entries, 4800)[1], {"accepted": 0, "refused": 1})

    def test_play_log_and_building_hp(self):
        from pathlib import Path
        from tempfile import TemporaryDirectory
        with TemporaryDirectory() as d:
            path = Path(d) / "play.log"
            path.write_text("player 1 attack submission refused: peace time: no attacks\n"
                            "player 2 move submission refused: peace time: no moves\n"
                            "player 2 attack submission refused: other\n")
            self.assertEqual(check.play_refusals(path), {1: 1, 2: 0})
        telemetry = {"buildings": [[0, [[1, "keep", 1, 0, 0, []]]]],
                     "building_hp": [[0, [[1, 100, 100]]], [20, [[1, 95, 100]]]]}
        self.assertEqual(check.building_hp_loss(telemetry, 4800), {1: 5, 2: 0})

    def test_any_unit_damage_not_mistaken_for_enemy_attribution(self):
        frames = [[0, [[3, "archer", 1, 0, 0, 10]]],
                  [20, [[3, "archer", 1, 0, 0, 7]]],
                  [4800, [[3, "archer", 1, 0, 0, 1]]]]
        self.assertEqual(check.unit_hp_loss({"frames": frames}, 4800), {1: 3, 2: 0})


if __name__ == "__main__":
    unittest.main()
