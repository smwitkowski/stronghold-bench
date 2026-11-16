"""Offline synthetic test for the R5 why summary."""
import gzip
import json
from pathlib import Path
import subprocess
import sys
import tempfile


def main():
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        run = root / "run"
        (run / "logs").mkdir(parents=True)
        tele = root / "tele"
        tele.mkdir()
        a, b = "llm:sol", "llm:luna"
        rows = []
        for match, p1, p2, winner in (("m1", a, b, 1), ("m2", b, a, None)):
            rows.append({"match_id": match, "p1": p1, "p2": p2})
            sol = 1 if p1 == a else 2
            luna = 3 - sol
            soldiers = [[i, "archer", sol, 100, 0, 10] for i in range(5)]
            tel = {"meta": {"match_id": match, "p1": p1, "p2": p2, "winner": winner,
                            "reason": "lord dead" if winner else "tick cap", "ticks": 20},
                   "buildings": [[0, [[10, "keep", sol, 0, 0, []], [11, "keep", luna, 100, 0, []]]]],
                   "frames": [[0, [[50, "lord", luna, 100, 0, 100], [51, "lord", sol, 0, 0, 100]]],
                              [10, soldiers + [[50, "lord", luna, 103, 8, 10], [51, "lord", sol, 0, 0, 100]]],
                              [20, soldiers + [[51, "lord", sol, 0, 0, 100]]]],
                   "economy": [[0, {str(luna): {"population": 10}}], [9, {str(luna): {"population": 12}}],
                               [11, {str(luna): {"population": 99}}]]}
            with gzip.open(tele / (match + ".telemetry.json.gz"), "wt") as stream:
                json.dump(tel, stream)
            (run / "logs" / (match + ".jsonl")).write_text("")
        (run / "results.jsonl").write_text("".join(json.dumps(row) + "\n" for row in rows))
        command = [sys.executable, str(Path(__file__).with_name("mvm_std_why.py")), "--run", "run", "--telemetry", str(tele), "--dir", str(root), "--a", a, "--b", b]
        result = subprocess.run(command, capture_output=True, text=True, check=True)
        lines = result.stdout.splitlines()
        first, second, arrival, distance, population = map(json.loads, lines[:5])
        assert first["arrival_tick"] == 10
        assert first["luna_lord_last_observed"] == {"distance_cells": 5.0, "last_seen_tick": 10, "zone": "home"}
        assert first["luna_population_at_arrival"] == {"value": 12, "sample_tick": 9, "source": "telemetry economy"}
        assert second["luna_lord_last_observed"] is None
        assert arrival["median"] == 10 and arrival["count"] == 2
        assert distance["median"] == 5 and distance["count"] == 1
        assert population["median"] == 12 and population["count"] == 2
        assert "Open questions:" in lines[5]
    print("MVM-STD-WHY PASS")


if __name__ == "__main__":
    main()
