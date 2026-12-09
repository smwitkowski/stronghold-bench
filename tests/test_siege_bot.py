from env.opponents import make_opponent


class FakeGame:
    def __init__(self):
        self.calls = []
        self.data = {
            "gold": 1000, "popularity": 70, "tax": 1, "rations": "normal",
            "population": 20, "housing": 24, "idle_peasants": 8,
            "stock": {"wood": 80, "apples": 80},
            "buildings": [{"type": t, "id": i, "x": 10, "y": 10} for i, t in enumerate(
                ["keep", "granary", "woodcutter", "woodcutter", "woodcutter", "woodcutter",
                 "apple_orchard", "apple_orchard", "apple_orchard", "apple_orchard", "apple_orchard",
                 "market", "mercenary_post", "engineers_guild"])],
            "units": ([{"id": i, "owner": 1, "type": "engineer", "x": 15, "y": 15} for i in range(1, 7)] +
                      [{"id": i, "owner": 1, "type": "slinger", "x": 15, "y": 15} for i in range(10, 16)] +
                      [{"id": i, "owner": 1, "type": "assassin", "x": 15, "y": 15} for i in range(20, 30)]),
            "minimap": [[80, 80, 2]],
            "enemy": {"walls": [[78, 78, 2, "wall"]],
                      "buildings": [{"id": 90, "type": "gatehouse", "x": 78, "y": 79}]},
        }

    def state(self):
        return self.data

    def look(self, x, y):
        self.calls.append(("look", x, y))
        return {"center": [x, y]}

    def find_sites(self, kind, limit=1, near=None):
        return [{"x": 16, "y": 16}]

    def __getattr__(self, name):
        def action(*args, **kwargs):
            self.calls.append((name, *args))
            if name == "recruit":
                self.data["gold"] -= args[1] * {"slinger": 12, "engineer": 30, "assassin": 60}[args[0]]
                self.data["idle_peasants"] -= args[1]
            if name == "build_siege":
                self.data["gold"] -= 150
            return {"queued": True}
        return action


def test_siege_tents_then_engine_orders_and_timed_assault():
    game = FakeGame()
    bot = make_opponent("siege", player=1)
    bot.step(game)
    tents = [c for c in game.calls if c[0] == "build_siege"]
    assert tents == [("build_siege", [1, 2, 3, 4], "battering_ram", 16, 16)]
    assert not any(c[0] == "attack" for c in game.calls)
    game.data["units"].append({"id": 40, "type": "battering_ram", "owner": 1, "x": 16, "y": 16})
    game.calls.clear()
    bot.step(game)
    assert ("build_siege", [5, 6], "catapult", 16, 16) in game.calls
    assert ("attack_building", [40], 90) in game.calls
    game.data["units"].append({"id": 41, "type": "catapult", "owner": 1, "x": 16, "y": 16})
    game.data["units"].append({"id": 100, "type": "lord", "owner": 2, "x": 80, "y": 80})
    game.calls.clear()
    bot.turn = bot.ASSAULT_TURN
    bot.step(game)
    assert any(call[0:2] == ("move", [41]) for call in game.calls)
    game.data["units"][-2].update(x=65, y=65)
    game.calls.clear()
    bot.step(game)
    assert ("attack_wall", [41], 78, 78) in game.calls
    assert ("attack", list(range(20, 30)), 100) in game.calls
    assert not (set(range(10, 16)) & bot.pools["assault_wave"])
    assert len(bot.pending) <= 36  # 12 per slice


def test_recruitment_keeps_gold_reserve_in_fake():
    game = FakeGame()
    game.data["units"] = []
    game.data["gold"] = 550
    bot = make_opponent("siege", player=1)
    for _ in range(72):
        bot.step(game)
        assert game.data["gold"] >= bot.RESERVE
        bot.resolved({"results": [{"ok": True} for _ in bot.pending]})
    assert any(call[0] == "recruit" for call in game.calls)
