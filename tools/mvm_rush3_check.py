"""Offline rush3 compatibility, behavior, and schedule checks."""
import ast
import subprocess
from pathlib import Path

from mvm_rush2_check import Fake, ROOT, mvm_bots, mvm_league, step


def compatibility():
    old = subprocess.check_output(["git", "show", "83dd1d2:tools/mvm_bots.py"], cwd=ROOT, text=True)
    current = (ROOT / "tools/mvm_bots.py").read_text()
    trees = [ast.parse(old), ast.parse(current)]
    for name in ("RushBot", "Rush2Bot", "AssaultBot", "Castle2Bot", "CastleAssaultBot"):
        nodes = [next(n for n in tree.body if isinstance(n, ast.ClassDef) and n.name == name) for tree in trees]
        assert ast.get_source_segment(old, nodes[0]) == ast.get_source_segment(current, nodes[1]), name
    namespace = {"__name__": "historical_mvm_bots"}
    exec(compile(old, "historical_mvm_bots.py", "exec"), namespace)
    for name, cls in namespace["POLICIES"].items():
        assert name in mvm_bots.POLICIES and mvm_bots.POLICIES[name].__name__ == cls.__name__, name
    assert mvm_bots.POLICIES["rush3"] is mvm_bots.Rush3Bot


def schedule():
    rows = mvm_league.load_schedule(str(ROOT / "tools/schedules/r8-rush3.json"))
    expected = {(seed, a, b) for seed in (1, 2, 3) for other in ("castle_assault", "castle2", "assault")
                for a, b in ((other, "rush3"), ("rush3", other))}
    assert len(rows) == 18 and {(r["seed"], r["p1"], r["p2"]) for r in rows} == expected
    assert all(r["scenario"] == "mvm-ltn-std-v1" for r in rows)
    for row in rows:
        other = row["p1"] if row["p1"] != "rush3" else row["p2"]
        assert row["unit_id"] == f"r8-rush3-s{row['seed']}-{other}-rush3"
        assert row["match_id"] == f"r8-rush3-s{row['seed']}-{row['p1']}-vs-{row['p2']}-p1"
    smoke = mvm_league.load_schedule(str(ROOT / "tools/schedules/r8-smoke.json"))
    assert len(smoke) == 2 and {(r["seed"], r["p1"], r["p2"], r["scenario"]) for r in smoke} == {
        (4, "rush3", other, "mvm-ltn-std-v1") for other in ("castle_assault", "castle2")}
    for row in smoke:
        assert row["match_id"] == f"r8-smoke-s4-rush3-vs-{row['p2']}-p1"
        assert row["unit_id"] == f"r8-smoke-s4-rush3-{row['p2']}"


def arrival():
    for cls, breach in ((mvm_bots.Rush2Bot, False), (mvm_bots.Rush3Bot, True)):
        game = Fake(army=(83, 100))
        bot = cls(1)
        calls = step(bot, game)
        assert any(n == "attack_wall" for n, _ in calls) == breach, calls
        if breach:
            wall = bot.wall
            for tick in (5200, 5400, 5600):
                game.data["tick"] = tick
                calls = step(bot, game)
                assert bot.wall == wall
                assert not any(n in ("attack", "attack_wall", "move") for n, _ in calls), calls
    game = Fake(army=(83, 100), ring=False)
    calls = step(mvm_bots.Rush3Bot(1), game)
    assert any(name == "attack" and args[1] == 9 for name, args in calls), calls


def guard():
    game = Fake(army=(70, 100), ring=False)
    game.data["units"] = [{"id": 100, "owner": 1, "type": "lord", "x": 10, "y": 10},
                          {"id": 9, "owner": 2, "type": "lord", "x": 100, "y": 100, "health": 100}]
    game.data["units"] += [{"id": i, "owner": 1, "type": "arabian_swordsman", "x": 10, "y": 10} for i in range(1, 9)]
    game.data["units"] += [{"id": i, "owner": 1, "type": "arabian_swordsman", "x": 70, "y": 100} for i in range(20, 25)]
    bot = mvm_bots.Rush3Bot(1)
    calls = step(bot, game)
    assert bot.army_at == (70, 100), bot.army_at
    march = [args for name, args in calls if name in ("move", "attack", "attack_wall") and set(args[0]) & set(range(20, 25))]
    assert march and all(set(args[0]) == set(range(20, 25)) for args in march), calls
    assert all(not (set(args[0]) & set(range(1, 9))) for name, args in calls if name in ("move", "attack", "attack_wall")), calls


def guard_orders():
    def fixture(x):
        game = Fake(army=(10, 10), ring=False)
        game.data["units"] = [{"id": 100, "owner": 1, "type": "lord", "x": 10, "y": 10}]
        game.data["units"] += [{"id": i, "owner": 1, "type": "arabian_swordsman", "x": x, "y": 10} for i in range(1, 9)]
        game.data["minimap"] = []
        return game
    game = fixture(10)
    game.data["units"] += [{"id": 90, "owner": 2, "type": "archer", "x": 18, "y": 10},
                           {"id": 91, "owner": 2, "type": "archer", "x": 14, "y": 10}]
    calls = step(mvm_bots.Rush3Bot(1), game)
    attack = next(i for i, (name, args) in enumerate(calls) if name == "attack" and args[1] == 91)
    assert calls[attack-1] == ("look", (14, 10)), calls
    assert set(calls[attack][1][0]) == set(range(1, 9)), calls
    game = fixture(18)
    calls = step(mvm_bots.Rush3Bot(1), game)
    assert any(name == "move" and set(args[0]) == set(range(1, 9)) and args[1:] == (10, 10) for name, args in calls), calls
    game = fixture(10)
    calls = step(mvm_bots.Rush3Bot(1), game)
    assert not any(name in ("move", "attack", "attack_wall") for name, _ in calls), calls
    bot = mvm_bots.Rush3Bot(1)
    step(bot, game)
    game.data["units"] = [u for u in game.data["units"] if u["id"] not in (1, 2)]
    game.data["units"] += [{"id": 20, "owner": 1, "type": "arabian_swordsman", "x": 25, "y": 10},
                           {"id": 21, "owner": 1, "type": "arabian_swordsman", "x": 26, "y": 10}]
    step(bot, game)
    assert bot.guard_ids == {3, 4, 5, 6, 7, 8, 20}, bot.guard_ids
    game.data["units"].append({"id": 22, "owner": 1, "type": "arabian_swordsman", "x": 24, "y": 10})
    step(bot, game)
    assert bot.guard_ids == {3, 4, 5, 6, 7, 8, 20, 22}, bot.guard_ids

    # Reversed input order makes ID the decisive tie-breaker.
    game = fixture(10)
    game.data["units"].append({"id": 9, "owner": 1, "type": "arabian_swordsman", "x": 10, "y": 10})
    game.data["units"] = list(reversed(game.data["units"]))
    bot = mvm_bots.Rush3Bot(1)
    step(bot, game)
    assert bot.guard_ids == set(range(1, 9)), bot.guard_ids


def home_defense_camera():
    # The resolver sees the final camera, not the camera at submission time.
    for ring in (False, True):
        game = Fake(army=(83, 100), ring=ring)
        game.data["units"].extend([
            {"id": 100, "owner": 1, "type": "lord", "x": 10, "y": 10},
            {"id": 90, "owner": 2, "type": "archer", "x": 14, "y": 10},
            *[{"id": i, "owner": 1, "type": "arabian_swordsman", "x": 10, "y": 10}
              for i in range(11, 19)],
        ])
        calls = step(mvm_bots.Rush3Bot(1), game)
        assert any(name == "attack" and args[1] == 90 for name, args in calls), calls
        assert not any(name == "attack" and args[1] == 9 for name, args in calls), calls
        assert any(name == "attack_wall" for name, args in calls) == ring, calls
        looks = [args for name, args in calls if name == "look"]
        assert looks[-1] == (10, 10) and game.visible(14, 10), calls


def debug_fields():
    import contextlib
    import io
    import os
    game = Fake(army=(83, 100))
    output = io.StringIO()
    previous = os.environ.get("MVM_BOT_DEBUG")
    os.environ["MVM_BOT_DEBUG"] = "1"
    try:
        with contextlib.redirect_stdout(output):
            step(mvm_bots.Rush3Bot(1), game)
    finally:
        if previous is None:
            del os.environ["MVM_BOT_DEBUG"]
        else:
            os.environ["MVM_BOT_DEBUG"] = previous
    text = output.getvalue()
    for field in ("phase=arrived", "phase=attack wall", "n=1", "guard=0", "guard_med=None", "tick 5000"):
        assert field in text, text
    game.data["units"] = []
    output = io.StringIO()
    os.environ["MVM_BOT_DEBUG"] = "1"
    try:
        with contextlib.redirect_stdout(output):
            step(mvm_bots.Rush3Bot(1), game)
    finally:
        if previous is None:
            del os.environ["MVM_BOT_DEBUG"]
        else:
            os.environ["MVM_BOT_DEBUG"] = previous
    assert "phase=no army" in output.getvalue() and "n=0" in output.getvalue(), output.getvalue()


def main():
    compatibility()
    schedule()
    arrival()
    guard()
    guard_orders()
    home_defense_camera()
    debug_fields()
    print("MVM_RUSH3_CHECK PASS")


if __name__ == "__main__":
    main()
