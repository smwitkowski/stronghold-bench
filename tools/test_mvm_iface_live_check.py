"""Offline tests for the live wall-interface check."""
import unittest

import mvm_iface_live_check as check


class InterfaceCheckTests(unittest.TestCase):
    def test_arguments(self):
        self.assertEqual(check.parse_args(["--image", "example:image"]).image, "example:image")
        with self.assertRaises(SystemExit):
            check.parse_args([])

    def test_find_free_line(self):
        self.assertEqual(check.find_wall_line(["BB.....", "BBBBBBB"], 10, 20, 10, 20), (12, 20))
        with self.assertRaises(RuntimeError):
            check.find_wall_line(["BBBBB"], 0, 0, 0, 0)

    def test_pass_requires_both_glyph_and_executed_refusal(self):
        old = {"ok": False, "error": "tile (11,12) is not free"}
        new = {"ok": False, "error": "tile (11,12): your own wall; nothing was placed"}
        self.assertTrue(check.passes(1, "~", old, 11, 12))
        self.assertTrue(check.passes(2, "#", new, 11, 12))
        self.assertFalse(check.passes(2, "~", new, 11, 12))
        self.assertFalse(check.passes(2, "#", old, 11, 12))
        self.assertFalse(check.passes(2, "#", {"ok": True}, 11, 12))
        self.assertFalse(check.passes(2, "#", new, 12, 12))


if __name__ == "__main__":
    unittest.main()
