"""Offline schedule and R5 continuation-rule checks."""
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
import mvm_r5_rules as rules

ROOT = Path(__file__).resolve().parent
SOL, LUNA, TERRA = rules.SOL, rules.LUNA, rules.TERRA
SPECS = {
    "std-anchors.json": ({1, 2, 3}, [("rush", "castle2"), ("rush", "assault"), ("castle2", "assault")]),
    "cdx-std-bots-s1.json": ({1}, [(m, b) for m in (SOL, LUNA) for b in rules.BOTS]),
    "cdx-std-bots-s2.json": ({2}, [(m, b) for m in (SOL, LUNA) for b in rules.BOTS]),
    "codex-std-more.json": ({6, 7, 8, 9}, [(SOL, LUNA)]),
    "cdx-std-view1.json": ({1, 2, 3}, [(SOL, LUNA)]),
    "cdx-terra-first.json": ({1, 2}, [(TERRA, SOL), (TERRA, LUNA)]),
    "cdx-terra-s3.json": ({3}, [(TERRA, SOL), (TERRA, LUNA)]),
    "cdx-terra-bots.json": ({1, 2}, [(TERRA, "castle2"), (TERRA, "rush")]),
}

class R5Checks(unittest.TestCase):
    def test_schedules(self):
        all_ids = set()
        for name, (seeds, pairs) in SPECS.items():
            rows = json.loads((ROOT / "schedules" / name).read_text())
            self.assertEqual(len(rows), 2 * len(seeds) * len(pairs))
            self.assertEqual({r["seed"] for r in rows}, seeds)
            for r in rows:
                self.assertEqual(r["scenario"], "mvm-ltn-std-v1")
                self.assertNotIn(r["match_id"], all_ids)
                all_ids.add(r["match_id"])
            for seed in seeds:
                for a, b in pairs:
                    pair = [r for r in rows if r["seed"] == seed and {r["p1"], r["p2"]} == {a, b}]
                    self.assertEqual({(r["p1"], r["p2"]) for r in pair}, {(a, b), (b, a)})
                    self.assertEqual(len({r["unit_id"] for r in pair}), 1)
            self.assertEqual(len({r["unit_id"] for r in rows}), len(seeds) * len(pairs))

    def test_stop_rules_and_cli(self):
        def results(schedule, winner):
            return [dict(r, winner=winner(r), reason="lord dead") for r in schedule]
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            for mode, source, target in [("skip-bots", "cdx-std-bots-s1.json", "cdx-std-bots-s2.json"), ("terra-draws", "cdx-terra-first.json", "cdx-terra-s3.json")]:
                schedule = json.loads((ROOT / "schedules" / source).read_text())
                # First pairing stops, second splits or has a non-draw, all others draw.
                def winner(r):
                    if mode == "skip-bots":
                        if {r["p1"], r["p2"]} == {SOL, "rush"}: return 1 if r["p1"] == SOL else 2
                        if {r["p1"], r["p2"]} == {SOL, "castle2"}: return 1
                        return None
                    if {r["p1"], r["p2"]} == {TERRA, LUNA} and r["seed"] == 1 and r["p1"] == TERRA: return 1
                    return None
                rows = results(schedule, winner)
                retried_error = dict(rows[0], error="earlier attempt failed")
                self.assertEqual(rules.decisions(rows + [retried_error], mode), rules.decisions(rows, mode))
                src = tmp / "results.jsonl"; src.write_text("".join(json.dumps(r) + "\n" for r in rows))
                out = tmp / "out.json"
                cmd = [sys.executable, str(ROOT / "mvm_r5_rules.py"), mode, "--results", str(src), "--schedule-in", str(ROOT / "schedules" / target), "--schedule-out", str(out)]
                text = subprocess.check_output(cmd, text=True)
                filtered = json.loads(out.read_text())
                self.assertIn("SKIP" if mode == "skip-bots" else "STOP", text)
                self.assertEqual(len(filtered), 10 if mode == "skip-bots" else 2)
                with self.assertRaises(ValueError): rules.decisions(rows[:-1], mode)
                if mode == "skip-bots":
                    rows[0]["reason"] = "timeout"
                    self.assertFalse(rules.decisions(rows, mode)[(SOL, "rush")])

if __name__ == "__main__":
    result = unittest.main(exit=False).result
    if not result.wasSuccessful():
        sys.exit(1)
    print("R5-SCHEDULES-RULES PASS")
