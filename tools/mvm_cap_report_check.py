#!/usr/bin/env python3
"""Synthetic end-to-end checks for cap counterfactual reporting."""
import gzip
import json
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent


def write_jsonl(path, rows):
    path.write_text("".join(json.dumps(row) + "\n" for row in rows))


def telemetry(lord1=80, lord2=50, gold1=100, gold2=200):
    # Integers are unnamed civilians/animals. The named engineer is military.
    return {
        "meta": {},
        "frames": [
            [0, [[1, "lord", 1, 0, 0, 100], [2, "lord", 2, 50, 0, 200],
                 [3, "archer", 1, 4, 0, 40], [7, "pikeman", 1, 4, 0, 10], [4, "engineer", 2, 47, 0, 30]]],
            [100, [[1, "lord", 1, 0, 0, lord1], [2, "lord", 2, 50, 0, lord2],
                   [3, "archer", 1, 4, 0, 30], [7, "pikeman", 1, 4, 0, 10], [4, "engineer", 2, 1, 0, 20],
                   [5, 12, 1, 0, 0, 999], [6, 13, 2, 50, 0, 999]]],
        ],
        "economy": [[0, {"1": {"gold": 50}, "2": {"gold": 150}}],
                    [100, {"1": {"gold": gold1}, "2": {"gold": gold2}}]],
        "buildings": [[0, [[10, "keep", 1, 0, 0, []], [11, "house", 1, 2, 0, []],
                            [12, "wall", 1, 3, 0, []], [20, "keep", 2, 50, 0, []],
                            [21, "house", 2, 48, 0, []]]]],
        "building_hp": [[0, [[10, 100, 100], [11, 100, 100], [12, 100, 100],
                              [20, 100, 100], [21, 100, 100]]],
                        [100, [[10, 90, 100], [11, 0, 100], [12, 100, 100],
                               [20, 0, 0], [21, 50, 100]]]],
    }


def run(*args):
    return subprocess.run([sys.executable, *map(str, args)], text=True, capture_output=True)


def main():
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        rows = [
            {"match_id": "cap1", "unit_id": "u1", "p1": "alpha", "p2": "beta", "winner": None, "reason": "tick cap", "ticks": 100, "extra": 9},
            {"match_id": "cap2", "unit_id": "u2", "p1": "alpha", "p2": "beta", "winner": None, "reason": "tick cap", "ticks": 100},
            {"match_id": "dead", "unit_id": "u3", "p1": "alpha", "p2": "beta", "winner": 2, "reason": "lord dead", "ticks": 90, "extra": "untouched"},
        ]
        results = root / "results.jsonl"
        second = root / "second.jsonl"
        write_jsonl(results, rows[:1])
        write_jsonl(second, rows[1:])
        cap2 = telemetry(100, 192, 100, 102)
        recovered = [unit.copy() for unit in cap2["frames"][-1][1]]
        recovered[0][5] = 70
        cap2["frames"].insert(1, [50, recovered])
        for row, data in ((rows[0], telemetry()), (rows[1], cap2)):
            data["meta"] = {k: row[k] for k in ("match_id", "p1", "p2", "ticks", "reason")}
            with gzip.open(root / f"{row['match_id']}.telemetry.json.gz", "wt") as f:
                json.dump(data, f)
        import mvm_cap_report as report
        measures = report.analyze_telemetry(telemetry())
        one, two = measures[1], measures[2]
        assert one == {"lord_health": .8, "military_count": 2, "military_hp": 40,
                       "gold": 100, "buildings": 1, "lord_hp_lost": .2,
                       "military_hp_change": -10, "gold_change": 50,
                       "enemy_near_lord": True, "lord_lost_health": True} or (
            abs(one["lord_hp_lost"] - .2) < 1e-9 and
            {k: v for k, v in one.items() if k != "lord_hp_lost"} == {
                "lord_health": .8, "military_count": 2, "military_hp": 40,
                "gold": 100, "buildings": 1, "military_hp_change": -10,
                "gold_change": 50, "enemy_near_lord": True, "lord_lost_health": True})
        assert two == {"lord_health": .25, "military_count": 1, "military_hp": 20,
                       "gold": 200, "buildings": 2, "lord_hp_lost": .75,
                       "military_hp_change": -10, "gold_change": 50,
                       "enemy_near_lord": False, "lord_lost_health": True}
        assert report.leader(100, 95) is None
        assert report.leader(100, 94.99) == 1
        assert report.leader(95, 100) is None
        assert report.leader(94.99, 100) == 2
        assert report.leader(0, 0) is None
        windowed = telemetry()
        windowed["frames"] = [windowed["frames"][0],
                              [5000, [[1, "lord", 1, 0, 0, 80], [2, "lord", 2, 50, 0, 200],
                                      [4, "engineer", 2, 1, 0, 20]]],
                              [10000, [[1, "lord", 1, 0, 0, 70], [2, "lord", 2, 50, 0, 200],
                                       [4, "engineer", 2, 47, 0, 20]]]]
        windowed["economy"] = [[0, {"1": {"gold": 10}, "2": {"gold": 20}}],
                                [10000, {"1": {"gold": 30}, "2": {"gold": 40}}]]
        recent = report.analyze_telemetry(windowed)
        assert not recent[1]["enemy_near_lord"] and recent[1]["lord_hp_lost"] == 0
        edge = telemetry()
        edge["frames"][-1][1][4][3:5] = [40, 0]
        assert report.analyze_telemetry(edge)[1]["enemy_near_lord"]
        edge["frames"][-1][1][4][3:5] = [40.01, 0]
        assert not report.analyze_telemetry(edge)[1]["enemy_near_lord"]
        out = root / "out"
        command = (HERE / "mvm_cap_report.py", "--results", results, "--results", second,
                   "--telemetry", root, "--out-dir", out)
        result = run(*command)
        assert result.returncode == 0, result.stderr
        assert "CAP-GAMES 2" in result.stdout
        games = [line for line in result.stdout.splitlines() if line.startswith("GAME ")]
        assert len(games) == 2, result.stdout
        leaders = [json.loads(line.split(" leaders=", 1)[1]) for line in games]
        expected_leaders = [
            {"lord_health": 1, "military_count": 1, "military_hp": 1, "gold": 2, "buildings": 2, "lexicographic": 1},
            {"lord_health": "=", "military_count": 1, "military_hp": 1, "gold": "=", "buildings": 2, "lexicographic": 1}]
        for actual, expected_line in zip(leaders, expected_leaders):
            assert all(actual[k] == v for k, v in expected_line.items()), actual
            assert {"lord_hp_lost", "military_hp_change", "gold_change"} <= actual.keys()
        assert result.stdout.count("SOURCE CAP-GAMES 1") == 2, result.stdout
        assert result.stdout.count("SOURCE LORD-LOSS 1/1") == 2, result.stdout
        assert "LORD-LOSS 2/2" in result.stdout
        assert "SOURCE RULE lord_health alpha W-D-L 1-0-0" in result.stdout
        assert "SOURCE RULE lord_health alpha W-D-L 0-1-0" in result.stdout
        expected = {"lord_health": [1, None], "military_hp": [1, 1],
                    "gold": [2, None], "buildings": [2, 2], "lexicographic": [1, 1]}
        for rule, winners in expected.items():
            path = out / f"tiebreak-{rule}.jsonl"
            output = [json.loads(line) for line in path.read_text().splitlines()]
            assert output[2] == rows[2]
            for original, changed, winner in zip(rows[:2], output[:2], winners):
                assert changed["winner"] == winner
                assert changed["reason"] != original["reason"]
                assert {k: v for k, v in changed.items() if k not in ("reason", "winner")} == {
                    k: v for k, v in original.items() if k not in ("reason", "winner")}
            rated = run(HERE / "mvm_league.py", "rate", "--results", path, "--resamples", "1000")
            assert rated.returncode == 0 and "error rows: 0" in rated.stdout, rated.stderr
        (root / "cap2.telemetry.json.gz").unlink()
        missing = run(*command)
        assert missing.returncode != 0 and "cap2" in missing.stderr
        malformed = telemetry()
        malformed["frames"][-1][1][0] = [1, "lord"]
        with gzip.open(root / "cap2.telemetry.json.gz", "wt") as f:
            json.dump(malformed, f)
        broken = run(*command)
        assert broken.returncode != 0, broken.stdout
        for key, bad in (("match_id", "other"), ("p1", "other"), ("p2", "other"),
                         ("ticks", 99), ("reason", "lord dead")):
            bad_data = telemetry()
            bad_data["meta"] = {k: rows[1][k] for k in ("match_id", "p1", "p2", "ticks", "reason")}
            bad_data["meta"][key] = bad
            with gzip.open(root / "cap2.telemetry.json.gz", "wt") as f:
                json.dump(bad_data, f)
            mismatch = run(*command)
            assert mismatch.returncode != 0, (key, mismatch.stdout)
    print("MVM_CAP_REPORT_CHECK PASS")


if __name__ == "__main__":
    main()
