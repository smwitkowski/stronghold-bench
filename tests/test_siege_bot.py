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
                      "buildings": [{"id": 90, "type": "gatehouse", "x": 78, "y": 79, "health": 100}]},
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
    game.data["units"] = [u for u in game.data["units"] if u["type"] != "assassin"]
    bot.step(game)
    game.data["units"].extend({"id": i, "owner": 1, "type": "assassin", "x": 15, "y": 15} for i in range(20, 30))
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
    bot.step(game)
    assert any(call[0:2] == ("move", [41]) for call in game.calls)
    game.data["units"][-2].update(x=65, y=65)
    game.calls.clear()
    bot.step(game)
    assert ("attack_wall", [41], 78, 78) in game.calls
    assert not any(call[0] == "attack" for call in game.calls)
    game.data["enemy"]["buildings"][0]["health"] = 90
    game.calls.clear()
    bot.step(game)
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


def test_empty_orchard_sites_cool_down_and_fall_back():
    game = FakeGame()
    game.data["buildings"] = [b for b in game.data["buildings"] if b["type"] in ("keep", "granary", "woodcutter")]
    searched = []
    def find_sites(kind, limit=1, near=None):
        searched.append(kind)
        return [] if kind == "apple_orchard" else [{"x": 16, "y": 16}]
    game.find_sites = find_sites
    bot = make_opponent("siege", player=1)
    bot._builder_step(game, game.data, game.data["buildings"][0])
    assert ("build", "hunters_post", 16, 16) in game.calls
    bot.turn += 1
    bot._builder_step(game, game.data, game.data["buildings"][0])
    assert searched.count("apple_orchard") == 1
    bot.turn = bot.SITE_RETRY_TURNS
    bot._builder_step(game, game.data, game.data["buildings"][0])
    assert searched.count("apple_orchard") == 2


def test_military_buildings_precede_optional_economic_expansion():
    game = FakeGame()
    game.data["buildings"] = [b for b in game.data["buildings"] if b["type"] not in ("mercenary_post", "engineers_guild")]
    bot = make_opponent("siege", player=1)
    bot._builder_step(game, game.data, game.data["buildings"][0])
    assert ("build", "mercenary_post", 16, 16) in game.calls
    game.data["buildings"].append({"type": "mercenary_post"})
    game.calls.clear()
    bot._builder_step(game, game.data, game.data["buildings"][0])
    assert ("build", "engineers_guild", 16, 16) in game.calls


def test_starting_troops_stay_home_until_siege_progress():
    game = FakeGame()
    game.data["units"] = [{"id": i, "type": "assassin", "owner": 1, "x": 15, "y": 15} for i in range(20, 32)]
    game.data["units"].append({"id": 100, "type": "lord", "owner": 2, "x": 80, "y": 80})
    bot = make_opponent("siege", player=1)
    bot.turn = 24
    bot.step(game)
    assert bot.pools["home_guard"] == set(range(20, 32))
    assert not any(c[0] == "attack" and c[-1] == 100 for c in game.calls)


def test_wall_disappearance_only_counts_when_tile_is_visible():
    game = FakeGame()
    bot = make_opponent("siege", player=1)
    bot.siege_targets["walls"] = {(78, 78)}
    game.data["enemy"]["walls"] = []
    game.data["view"] = {"rows": [[10, 0, 20]]}
    bot._offense_step(game, game.data, {"x": 10, "y": 10})
    assert not bot.breached
    game.data["view"] = {"rows": [[78, 70, 85]]}
    bot._offense_step(game, game.data, {"x": 10, "y": 10})
    assert bot.breached


def test_catapult_uses_remaining_engineers_after_ram_crew_disappears():
    game = FakeGame()
    bot = make_opponent("siege", player=1)
    bot.step(game)
    game.data["units"] = [u for u in game.data["units"] if u["id"] not in (1, 2, 3, 4)]
    game.data["units"].append({"id": 40, "type": "battering_ram", "owner": 1, "x": 16, "y": 16})
    game.calls.clear()
    bot.step(game)
    assert ("build_siege", [5, 6], "catapult", 16, 16) in game.calls


def test_hunters_site_search_is_backed_off_for_twelve_turns():
    game = FakeGame()
    game.data["buildings"] = [b for b in game.data["buildings"] if b["type"] in ("keep", "granary", "woodcutter")]
    searched = []
    def find_sites(kind, limit=1, near=None):
        searched.append((bot.turn, kind))
        return []
    game.find_sites = find_sites
    bot = make_opponent("siege", player=1)
    for turn in range(25):
        bot.turn = turn
        bot._builder_step(game, game.data, game.data["buildings"][0])
    assert [turn for turn, kind in searched if kind == "hunters_post"] == [0, 12, 24]
    assert [turn for turn, kind in searched if kind == "apple_orchard"] == [0, 12, 24]


def test_site_search_is_backed_off_when_build_fails():
    game = FakeGame()
    game.data["buildings"] = [b for b in game.data["buildings"] if b["type"] in ("keep", "granary", "woodcutter")]
    searched = []
    def find_sites(kind, limit=1, near=None):
        searched.append((bot.turn, kind))
        return [{"x": 16, "y": 16}]
    game.find_sites = find_sites
    bot = make_opponent("siege", player=1)
    bot.order = lambda *args, **kwargs: None
    for turn in range(13):
        bot.turn = turn
        bot._builder_step(game, game.data, game.data["buildings"][0])
    assert [turn for turn, kind in searched if kind == "hunters_post"] == [0, 12]


def test_siege_attack_opens_assault_after_six_turns_and_reissues():
    game = FakeGame()
    game.data["units"].append({"id": 40, "type": "battering_ram", "owner": 1, "x": 16, "y": 16})
    game.data["units"].append({"id": 100, "type": "lord", "owner": 2, "x": 80, "y": 80})
    bot = make_opponent("siege", player=1)
    bot.starting_units_assigned = True
    for turn in range(8):
        bot.turn = turn
        game.calls.clear()
        bot.step(game)
        attacks = [c for c in game.calls if c[0] == "attack" and c[-1] == 100]
        assert bool(attacks) == (turn >= 6)


def test_reserve_buys_assassins_once_both_engines_stand_and_not_after_dispatch():
    game = FakeGame()
    game.data["gold"] = 470  # held as the 400-gold reserve: an 18-assassin wave meets the lord's guard alone
    game.data["idle_peasants"] = 20
    bot = make_opponent("siege", player=1)
    bot.pools.update(home_guard=set(range(10, 16)), engineers=set(range(1, 7)), assault_wave=set(range(20, 38)))
    bot._recruit_step(game, game.data)
    assert not any(c[0] == "recruit" for c in game.calls)
    game.data["units"] += [{"id": 40, "type": "battering_ram", "owner": 1, "x": 16, "y": 16},
                           {"id": 41, "type": "catapult", "owner": 1, "x": 16, "y": 16}]
    bot._recruit_step(game, game.data)
    assert [c for c in game.calls if c[0] == "recruit"] == [("recruit", "assassin", 7)]
    game.calls.clear()
    game.data["gold"] = 470  # enough for the armed wave again, so only the breach guard stops the spend
    bot.breached = True
    bot._recruit_step(game, game.data)
    assert not any(c[0] == "recruit" for c in game.calls)


def test_timer_waits_for_the_armed_wave_but_not_forever():
    game = FakeGame()
    game.data["units"] += [{"id": 40, "type": "battering_ram", "owner": 1, "x": 16, "y": 16},
                           {"id": 41, "type": "catapult", "owner": 1, "x": 16, "y": 16}]
    bot = make_opponent("siege", player=1)
    bot.pools["assault_wave"] = set(range(20, 30))
    bot.siege_engaged_turn = 0
    bot.turn = 6
    bot._offense_step(game, game.data, {"x": 10, "y": 10})
    assert not bot.breached
    bot.turn = 16
    bot._offense_step(game, game.data, {"x": 10, "y": 10})
    assert bot.breached
    bot = make_opponent("siege", player=1)
    bot.pools["assault_wave"] = set(range(20, 46))
    bot.siege_engaged_turn, bot.turn = 0, 6
    bot._offense_step(game, game.data, {"x": 10, "y": 10})
    assert bot.breached
