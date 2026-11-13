"""Offline checks for the queued-build smoke's map comparison."""
import unittest

import real_smoke


class FootprintOutcomeTest(unittest.TestCase):
    def test_build_checks_map_and_refusals(self):
        order = ("build", "hovel", 10, 20)
        self.assertEqual(real_smoke.footprint_outcome(order, {"ok": True}, {("hovel", 10, 20)}, set()), "accepted")
        self.assertEqual(real_smoke.footprint_outcome(order, {"ok": True}, set(), set()), "accepted_dropped")
        self.assertEqual(real_smoke.footprint_outcome(order, {"ok": False, "error": "the game did not place it"}, set(), set()), "reported_dropped")
        self.assertIsNone(real_smoke.footprint_outcome(order, {"ok": False, "error": "not free"}, set(), set()))

    def test_partial_wall_is_dropped(self):
        order = ("build_wall", 2, 3, 4, 3)
        self.assertEqual(real_smoke.footprint_outcome(order, {"ok": True}, set(), {(2, 3), (3, 3)}), "accepted_dropped")
        self.assertEqual(real_smoke.footprint_outcome(order, {"ok": True}, set(), {(2, 3), (3, 3), (4, 3)}), "accepted")


if __name__ == "__main__":
    unittest.main()
