"""Offline rush2 behavior, compatibility, and schedule checks."""
import ast
import copy
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "tools"), str(ROOT / "sdk")]
import mvm_bots
import mvm_league


def compatibility():
    old = subprocess.check_output(["git", "show", "a67627a:tools/mvm_bots.py"], cwd=ROOT, text=True)
    trees = [ast.parse(old), ast.parse((ROOT / "tools/mvm_bots.py").read_text())]
    for name in ("RushBot", "AssaultBot", "Castle2Bot", "CastleAssaultBot"):
        nodes = [next(n for n in tree.body if isinstance(n, ast.ClassDef) and n.name == name) for tree in trees]
        assert ast.get_source_segment(old, nodes[0]) == ast.get_source_segment((ROOT / "tools/mvm_bots.py").read_text(), nodes[1]), name
    # Execute historical module to derive the complete pre-existing registry, not a hand-picked subset.
    namespace = {"__name__": "historical_mvm_bots"}
    exec(compile(old, "historical_mvm_bots.py", "exec"), namespace)
    for name, cls in namespace["POLICIES"].items():
        assert name in mvm_bots.POLICIES and mvm_bots.POLICIES[name].__name__ == cls.__name__, name
    assert mvm_bots.POLICIES["rush2"] is mvm_bots.Rush2Bot


def schedule():
    rows = mvm_league.load_schedule(str(ROOT / "tools/schedules/r7-rush2.json"))
    expected = {(seed, a, b) for seed in (1, 2, 3) for other in ("castle_assault", "castle2")
                for a, b in ((other, "rush2"), ("rush2", other))}
    assert len(rows) == 12 and {(r["seed"], r["p1"], r["p2"]) for r in rows} == expected
    assert all(r["scenario"] == "mvm-ltn-std-v1" for r in rows)
    for row in rows:
        other = row["p1"] if row["p1"] != "rush2" else row["p2"]
        assert row["unit_id"] == f"r7-rush2-s{row['seed']}-{other}-rush2"
        assert row["match_id"] == f"r7-rush2-s{row['seed']}-{row['p1']}-vs-{row['p2']}-p1"
    for seed in (1, 2, 3):
        for other in ("castle_assault", "castle2"):
            pair = [r for r in rows if r["seed"] == seed and other in (r["p1"], r["p2"])]
            assert len({r["unit_id"] for r in pair}) == 1 and len({r["match_id"] for r in pair}) == 2
    assert len({r["unit_id"] for r in rows}) == 6
    smoke = mvm_league.load_schedule(str(ROOT / "tools/schedules/r7-smoke.json"))
    assert len(smoke) == 1 and (smoke[0]["seed"], smoke[0]["p1"], smoke[0]["p2"], smoke[0]["scenario"]) == (4, "rush2", "castle2", "mvm-ltn-std-v1")
    assert smoke[0]["match_id"] == "r7-smoke-s4-rush2-vs-castle2-p1"
    assert smoke[0]["unit_id"] == "r7-smoke-s4-rush2-castle2"


class Fake:
    def __init__(self, army=(50, 100), ring=True):
        self.rows = [["."] * 400 for _ in range(400)]
        self.ring = {(x, y) for x in range(85, 116) for y in range(85, 116)
                     if x in (85, 115) or y in (85, 115)} if ring else set()
        for x, y in self.ring:
            self.rows[y][x] = "~"
        for y in range(97, 104):
            for x in range(97, 104):
                self.rows[y][x] = "B"
        self.data = {"tick": 5000, "peace_ticks_left": 0, "gold": 0, "idle_peasants": 0,
                     "buildings": [{"type": "mercenary_post"}],
                     "units": [{"id": 1, "owner": 1, "type": "arabian_swordsman", "x": army[0], "y": army[1]},
                               {"id": 9, "owner": 2, "type": "lord", "x": 100, "y": 100, "health": 100}],
                     "minimap": [[100, 100, 2]],
                     "enemy": {"walls": [[x, y, 2, "wall"] for x, y in sorted(self.ring)] + [[97, 100, 2, "wall"]],
                               "buildings": [{"id": 8, "type": "keep", "x": 97, "y": 97}]}}
        self.calls = []
        self.camera = army
    def visible(self, x, y):
        return abs(x - self.camera[0]) <= 20 and abs(y - self.camera[1]) <= 20
    def state(self):
        data = copy.deepcopy(self.data)
        data["units"] = [u for u in data["units"] if u["owner"] == 1 or self.visible(u["x"], u["y"])]
        data["enemy"]["walls"] = [w for w in data["enemy"]["walls"] if self.visible(*w[:2])]
        data["enemy"]["buildings"] = [b for b in data["enemy"]["buildings"] if self.visible(b["x"], b["y"])]
        return data
    def map(self, x0=0, y0=0, x1=399, y1=399):
        return "\n".join("".join(row[x0:x1+1]) for row in self.rows[y0:y1+1])
    def look(self, x, y):
        self.calls.append(("look", (x, y)))
        self.camera = (x, y)
        state = self.state()
        return {"center": [x, y], "units": [u for u in state["units"] if self.visible(u["x"], u["y"])],
                "buildings": state["enemy"]["buildings"]}
    def __getattr__(self, name):
        if name not in ("attack", "attack_wall", "move", "recruit", "build"):
            raise AttributeError(name)
        def order(*args): self.calls.append((name, args))
        return order


def step(bot, game):
    game.calls.clear()
    bot.step(game)
    bot.resolved({"results": [{"ok": True} for _ in bot.pending]})
    for i, (name, args) in enumerate(game.calls):
        if name == "attack" and args[1] == 9:
            prior = [call for call in game.calls[:i] if call[0] == "look"]
            lord = next(u for u in game.data["units"] if u["id"] == 9)
            assert prior and prior[-1] == ("look", (lord["x"], lord["y"])), game.calls
    return list(game.calls)


def behavior():
    bot, game = mvm_bots.Rush2Bot(1), Fake()
    calls = step(bot, game)
    moves = [args for name, args in calls if name == "move"]
    assert moves, calls
    x, y = moves[-1][1:]
    assert (x, y) not in game.ring and not (85 < x < 115 and 85 < y < 115)
    assert (x-100)**2 + (y-100)**2 < 50**2 and game.rows[y][x] in ".,", calls

    bot, game = mvm_bots.Rush2Bot(1), Fake(army=(83, 100))
    attacks = []
    for tick in range(5000, 8501, 200):
        game.data["tick"] = tick
        calls = step(bot, game)
        attacks.extend(args for name, args in calls if name == "attack_wall")
        if attacks: break
    assert len(attacks) == 1, calls
    wall = tuple(attacks[0][1:])
    assert wall in game.ring and wall != (97, 100), wall
    for tick in (tick + 200, tick + 400, tick + 600):
        game.data["tick"] = tick
        calls = step(bot, game)
        assert not any(name in ("attack", "attack_wall", "move") for name, _ in calls), calls

    bot, game = mvm_bots.Rush2Bot(1), Fake(army=(83, 100), ring=False)
    calls = step(bot, game)
    assert any(name == "attack" and args[1] == 9 for name, args in calls), calls

    # A held army far from the enemy and with no visible walls must not go idle.
    bot, game = mvm_bots.Rush2Bot(1), Fake(army=(30, 30))
    for tick in range(5000, 7801, 400):
        game.data["tick"] = tick
        calls = step(bot, game)
        assert any(name in ("attack", "attack_wall", "move") for name, _ in calls), (tick, calls)

    # Representative post-peace positions, including units on blocked buildings.
    for army in ((30, 30), (70, 90), (84, 100), (86, 100), (97, 100), (100, 100), (200, 200)):
        bot, game = mvm_bots.Rush2Bot(1), Fake(army=army)
        calls = step(bot, game)
        assert any(name in ("attack", "attack_wall", "move") for name, _ in calls), (army, calls)


def pocket_regression():
    game = Fake(army=(263, 204))
    window = ["......KKKKKKKss^s", "......KKKKKKK~^^^", "...^..KKKKKKKss^s",
              "..^^..KKKKKKKss~s", "...^.^^.BBB......", "......BBBBBBB....",
              "......BBBBBBB....", "......BBBBBBB...."]
    for y, row in enumerate(window, 198):
        game.rows[y][255:272] = row
    game.rows[206][261:268] = "BBBBBBB"
    game.data["units"][1].update(x=138, y=207)
    game.data["minimap"] = [[138, 207, 2]]
    game.data["enemy"]["buildings"] = [{"id": 8, "type": "keep", "x": 135, "y": 204}]
    for y in range(204, 211):
        for x in range(135, 142):
            game.rows[y][x] = "B"
    for x in range(126, 151):
        game.rows[195][x] = game.rows[219][x] = "~"
    for y in range(195, 220):
        game.rows[y][126] = game.rows[y][150] = "~"
    calls = step(mvm_bots.Rush2Bot(1), game)
    move = next(args for name, args in calls if name == "move")
    assert move[1] < 255, move


def staging_arrival_regression():
    game = Fake(army=(165, 207), ring=False)
    game.data["units"][1].update(x=138, y=207)
    game.data["minimap"] = [[138, 207, 2]]
    game.data["enemy"]["buildings"] = [{"id": 8, "type": "keep", "x": 135, "y": 204}]
    game.ring = {(x, y) for x in range(114, 162) for y in range(183, 232)
                 if x in (114, 161) or y in (183, 231)}
    for x, y in game.ring:
        game.rows[y][x] = "~"
    for y in range(204, 211):
        for x in range(135, 142):
            game.rows[y][x] = "B"
    game.data["enemy"]["walls"] = [[x, y, 2, "wall"] for x, y in sorted(game.ring)]
    bot = mvm_bots.Rush2Bot(1)
    for tick in range(5000, 8001, 200):
        game.data["tick"] = tick
        calls = step(bot, game)
        if any(name == "attack_wall" for name, _ in calls):
            break
    assert any(name == "attack_wall" and tuple(args[1:]) in game.ring for name, args in calls), calls

    # With a camera that cannot see the ring from the army, retry toward the lord.
    game = Fake(army=(165, 207), ring=False)
    game.data["units"][1].update(x=138, y=207)
    game.data["minimap"] = [[138, 207, 2]]
    game.data["enemy"]["buildings"] = [{"id": 8, "type": "keep", "x": 135, "y": 204}]
    game.ring = {(x, y) for x in range(114, 162) for y in range(183, 232)
                 if x in (114, 161) or y in (183, 231)}
    for x, y in game.ring:
        game.rows[y][x] = "~"
    for y in range(204, 211):
        for x in range(135, 142):
            game.rows[y][x] = "B"
    game.data["enemy"]["walls"] = [[x, y, 2, "wall"] for x, y in sorted(game.ring)]
    game.visible = lambda x, y: ((x, y) == (138, 207) or
                                 game.camera != (165, 207) and abs(x - game.camera[0]) <= 12 and abs(y - game.camera[1]) <= 12)
    bot = mvm_bots.Rush2Bot(1)
    for tick in range(5000, 8001, 200):
        game.data["tick"] = tick
        calls = step(bot, game)
        if any(name == "attack_wall" for name, _ in calls):
            break
    assert any(name == "attack_wall" for name, _ in calls), calls
    assert ("look", (151, 207)) in calls, calls


def main():
    staging_arrival_regression()
    pocket_regression()
    compatibility()
    schedule()
    behavior()
    print("MVM_RUSH2_CHECK PASS")


if __name__ == "__main__":
    main()
