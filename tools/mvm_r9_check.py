#!/usr/bin/env python3
"""Offline regression checks for R9 guards, reporting and schedules."""
import ast
import copy
import json
import subprocess
import sys
import tempfile
from pathlib import Path

from mvm_rush3_check import Fake, ROOT, mvm_bots, mvm_league, step


def historical(revision):
    return subprocess.check_output(["git", "show", f"{revision}:tools/mvm_bots.py"], cwd=ROOT, text=True)


def compatibility():
    old, current = historical("77e54a9"), (ROOT / "tools/mvm_bots.py").read_text()
    trees = [ast.parse(old), ast.parse(current)]
    for name in ("RushBot", "Rush2Bot", "AssaultBot", "Castle2Bot", "CastleAssaultBot"):
        nodes = [next(n for n in tree.body if isinstance(n, ast.ClassDef) and n.name == name) for tree in trees]
        assert ast.get_source_segment(old, nodes[0]) == ast.get_source_segment(current, nodes[1]), name


def differential():
    old = historical("993d13b")
    namespace = {"__name__": "historical_mvm_bots"}
    exec(compile(old, "historical_mvm_bots.py", "exec"), namespace)
    bots = [namespace["Rush3Bot"](1), mvm_bots.Rush3Bot(1)]
    games = [Fake(army=(83, 100)), Fake(army=(83, 100))]
    for game in games:
        game.data["units"].extend([
            {"id": 100, "owner": 1, "type": "lord", "x": 10, "y": 10},
            *[{"id": i, "owner": 1, "type": "arabian_swordsman", "x": 10, "y": 10} for i in range(11, 22)]])
    for stage in ("peace", "pick", "threat", "away", "deaths", "arrival"):
        for game in games:
            game.data["tick"] += 200
            game.data["peace_ticks_left"] = 100 if stage == "peace" else 0
            game.data["units"] = [u for u in game.data["units"] if u["id"] != 90]
            if stage == "threat":
                game.data["units"].append({"id": 90, "owner": 2, "type": "archer", "x": 14, "y": 10})
            if stage == "away":
                for u in game.data["units"]:
                    if 11 <= u["id"] <= 18: u["x"] = 20
            if stage == "deaths":
                game.data["units"] = [u for u in game.data["units"] if u["id"] not in (11, 12)]
        calls = []
        for bot, game in zip(bots, games):
            game.calls.clear()
            bot.step(game)
            bot.resolved({"results": [{"ok": True} for _ in bot.pending]})
            calls.append(list(game.calls))
        assert calls[0] == calls[1], (stage, calls)
        assert bots[0].guard_ids == bots[1].guard_ids, stage
    # Separate arrival scenario keeps the defending units from shifting the army median.
    games = [Fake(army=(83, 100)), Fake(army=(83, 100))]
    bots = [namespace["Rush3Bot"](1), mvm_bots.Rush3Bot(1)]
    calls = [step(bot, game) for bot, game in zip(bots, games)]
    assert calls[0] == calls[1] and any(n == "attack_wall" for n, _ in calls[0]), calls


def variants():
    game = Fake(army=(83, 100), ring=False)
    game.data["units"].extend([
        {"id": 100, "owner": 1, "type": "lord", "x": 10, "y": 10},
        {"id": 90, "owner": 2, "type": "archer", "x": 14, "y": 10},
        *[{"id": i, "owner": 1, "type": "arabian_swordsman", "x": 10, "y": 10} for i in range(11, 30)]])
    bot = mvm_bots.Rush3G0Bot(1)
    calls = step(bot, game)
    assert not bot.guard_ids and any(n == "attack" and a[1] == 9 for n, a in calls), calls
    for tick in (5200, 5400):
        game.data["tick"] = tick
        step(bot, game)
        assert not bot.guard_ids
    game = Fake(army=(83, 100), ring=False)
    game.data["units"] = [{"id": 100, "owner": 1, "type": "lord", "x": 10, "y": 10},
        {"id": 9, "owner": 2, "type": "lord", "x": 100, "y": 100},
        *[{"id": i, "owner": 1, "type": "arabian_swordsman", "x": 10+(i-200)//2, "y": 10} for i in range(201, 221)]]
    bot = mvm_bots.Rush3G16Bot(1)
    step(bot, game)
    assert bot.guard_ids == set(range(201, 217)), bot.guard_ids
    game.data["units"] = [u for u in game.data["units"] if u["id"] not in (201, 202)]
    step(bot, game)
    assert bot.guard_ids == set(range(203, 219)), bot.guard_ids


def schedules():
    expected = {
        "smoke": {(4, p, "castle_assault") for p in ("rush3_g0", "rush3_g16")},
        "guard": {(seed, a, b) for seed in (1, 2, 3) for p in ("rush3_g0", "rush3_g16") for a, b in ((p, "castle_assault"), ("castle_assault", p))},
        "family": {(seed, a, b) for seed in (1, 2, 3) for p in ("rush", "rush2") for a, b in (("rush3", p), (p, "rush3"))},
    }
    for name, wanted in expected.items():
        rows = mvm_league.load_schedule(str(ROOT / f"tools/schedules/r9-{name}.json"))
        assert len(rows) == len(wanted) and {(r["seed"], r["p1"], r["p2"]) for r in rows} == wanted
        assert len({r["match_id"] for r in rows}) == len(rows)
        assert all(r["scenario"] == "mvm-ltn-std-v1" and all(mvm_league.known_policy(r[p]) for p in ("p1", "p2")) for r in rows)
        if name != "smoke":
            for seed, a, b in wanted:
                pair = [r for r in rows if r["seed"] == seed and {r["p1"], r["p2"]} == {a, b}]
                assert len(pair) == 2 and pair[0]["unit_id"] == pair[1]["unit_id"]


def report():
    with tempfile.TemporaryDirectory() as td:
        root = Path(td); cap = root / "cap"; cap.mkdir(); out = root / "out"
        rows = [dict(match_id="a", p1="castle2", p2="rush", ticks=10000, reason="tick cap", winner=None),
                dict(match_id="b", p1="rush", p2="castle2", ticks=10000, reason="tick cap", winner=None),
                dict(match_id="c", p1="castle2", p2="llm:test", ticks=10000, reason="tick cap", winner=None),
                dict(match_id="d", p1="rush", p2="rush2", ticks=10000, reason="tick cap", winner=None),
                dict(match_id="e", p1="rush", p2="rush2", ticks=9000, reason="lord dead", winner=1)]
        def write(path, values): path.write_text("".join(json.dumps(v) + "\n" for v in values))
        results = root / "results.jsonl"; write(results, rows)
        write(cap / "tiebreak-lord_health.jsonl", [dict(r, winner=w) for r, w in zip(rows, (1, 2, None, 1, 1))])
        replay = root / "replay.log"
        scores = [(100, 50), (100, 100), (40, 80)]
        replay.write_text("noise\n" + "".join("SCORE " + r["match_id"] + " " + json.dumps({"1": {"score": a, "game_score": a+7}, "2": {"score": b, "game_score": b+7}, "tick": 10000}) + "\n" for r, (a, b) in zip(rows, scores)))
        cmd = [sys.executable, str(ROOT / "tools/mvm_score_report.py"), "--replays", str(replay), "--cap-dir", str(cap), "--results", str(results), "--out-dir", str(out)]
        missing = subprocess.run(cmd, cwd=ROOT, text=True, capture_output=True)
        assert missing.returncode != 0 and "SCORE-GAMES 3 MISSING 1" in missing.stdout, (missing.stdout, missing.stderr)
        ok = subprocess.run(cmd + ["--allow-missing"], cwd=ROOT, text=True, capture_output=True)
        assert ok.returncode == 0, (ok.stdout, ok.stderr)
        for text in ("SCORE-GAMES 3 MISSING 1", "AGREE-LORD-DECIDED 1/2", "CASTLE2-STANDOFFS-SIDES-CASTLE2 1/2", "RULE score castle2 W-D-L"):
            assert text in ok.stdout, ok.stdout
        assert sum(line.startswith("GAME ") for line in ok.stdout.splitlines()) == 4, ok.stdout
        output = [json.loads(line) for line in (out / "tiebreak-score.jsonl").read_text().splitlines()]
        by_id = {r["match_id"]: r for r in output}
        for match, winner in (("a", 1), ("b", None), ("c", 2)):
            assert by_id[match]["winner"] == winner and by_id[match]["reason"] == "tick cap tiebreak score", by_id
        assert by_id["e"] == rows[-1]


def score_format():
    scores = {1: {"score": 12, "game_score": 14}, 2: {"score": 8, "game_score": 9}}
    line = mvm_league.format_score_line("match", scores, tick=10000)
    assert line == "SCORE match " + json.dumps({"1": scores[1], "2": scores[2], "tick": 10000}, sort_keys=True), line
    no_tick = mvm_league.format_score_line("match", scores)
    assert no_tick.startswith("SCORE match ")
    assert json.loads(no_tick.removeprefix("SCORE match "))["1"] == scores[1]


def main():
    compatibility(); differential(); variants(); schedules(); report(); score_format()
    print("MVM_R9_CHECK PASS")


if __name__ == "__main__": main()
