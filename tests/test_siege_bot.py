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
    game.data["enemy"]["buildings"][0]["health"] = 90  # damaged, still standing: the wave holds
    game.calls.clear()
    bot.step(game)
    assert not any(call[0] == "attack" for call in game.calls)
    game.data["enemy"]["buildings"] = []  # the gate's tile is in view and the gate is gone
    game.data["view"] = {"rows": [[79, 70, 85]]}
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


def test_unbreached_siege_opens_assault_after_the_hold_and_reissues():
    game = FakeGame()
    game.data["units"].append({"id": 40, "type": "battering_ram", "owner": 1, "x": 16, "y": 16})
    game.data["units"].append({"id": 100, "type": "lord", "owner": 2, "x": 80, "y": 80})
    bot = make_opponent("siege", player=1)
    bot.starting_units_assigned = True
    for turn in range(bot.GATE_HOLD_CAP + 2):  # the gate never loses health: the cap sends the wave
        bot.turn = turn
        game.calls.clear()
        bot.step(game)
        attacks = [c for c in game.calls if c[0] == "attack" and c[-1] == 100]
        assert bool(attacks) == (turn >= bot.GATE_HOLD_CAP)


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


def _engines_game(gate=True):
    game = FakeGame()
    game.data["units"] += [{"id": 40, "type": "battering_ram", "owner": 1, "x": 16, "y": 16},
                           {"id": 41, "type": "catapult", "owner": 1, "x": 60, "y": 60}]
    if not gate:
        game.data["enemy"]["buildings"] = []
    return game


def _hold(bot, game, turns, health=None):
    """Step the offense through `turns`; health(turn) sets the gate's shown health first. Returns the dispatch turn."""
    for turn in turns:
        if health is not None and game.data["enemy"]["buildings"]:
            game.data["enemy"]["buildings"][0]["health"] = health(turn)
        bot.turn = turn
        bot._offense_step(game, game.data, {"x": 10, "y": 10})
        if bot.breached:
            return turn
    return None


def test_no_gatehouse_keeps_the_old_timer():
    for wave, wait in ((10, 16), (26, 6)):  # wave still being bought: 6 + 10 turns; full wave: 6
        game = _engines_game(gate=False)
        bot = make_opponent("siege", player=1)
        bot.pools["assault_wave"] = set(range(20, 20 + wave))
        bot.siege_engaged_turn = 0
        assert _hold(bot, game, range(1, 60)) == wait


def test_a_dropping_gate_holds_the_wave_past_the_old_timer_until_it_falls():
    # Saladin s1 live: engaged 15, the gate shows 100 until 46, then drops every turn and falls at 52.
    game = _engines_game()
    bot = make_opponent("siege", player=1)
    bot.pools["assault_wave"] = set(range(20, 46))
    bot.siege_engaged_turn = 15
    shown = {46: 90, 47: 80, 48: 60, 49: 40, 50: 30, 51: 20}
    assert _hold(bot, game, range(15, 52), lambda t: shown.get(t, 100)) is None
    assert bot.siege_targets["gates"] and bot.gate_drop_turn == 51
    game.data["enemy"]["buildings"] = []
    game.data["view"] = {"rows": [[79, 70, 85]]}
    assert _hold(bot, game, [52]) == 52


def test_a_stalled_gate_sends_the_wave_after_the_stall_turns():
    game = _engines_game()
    bot = make_opponent("siege", player=1)
    bot.siege_engaged_turn = 0
    shown = {30: 90, 31: 80}  # the ram dies at the gate
    stop = 31 + bot.GATE_STALL_TURNS
    assert stop < bot.GATE_HOLD_CAP
    assert _hold(bot, game, range(0, 60), lambda t: shown.get(t, 100 if t < 30 else 80)) == stop


def test_the_cap_sends_the_wave_even_while_the_gate_keeps_dropping():
    game = _engines_game()
    bot = make_opponent("siege", player=1)
    bot.siege_engaged_turn = 0
    # Health never seen dropping (ram still walking), then a slow drop: each stays under the cap.
    assert _hold(bot, game, range(0, 100), lambda t: 100) == bot.GATE_HOLD_CAP
    bot = make_opponent("siege", player=1)
    bot.siege_engaged_turn = 0
    assert _hold(bot, game, range(0, 100), lambda t: max(10, 100 - t)) == bot.GATE_HOLD_CAP


def test_a_damaged_gate_does_not_count_as_fallen():
    game = _engines_game()
    bot = make_opponent("siege", player=1)
    bot.siege_engaged_turn, bot.turn = 0, 16
    bot._offense_step(game, game.data, {"x": 10, "y": 10})  # the ram targets gate 90 at (78, 79)
    game.data["enemy"]["buildings"][0]["health"] = 10
    bot.turn = 17
    bot._offense_step(game, game.data, {"x": 10, "y": 10})
    assert not bot.breached
    game.data["enemy"]["buildings"][0]["health"] = 0
    bot.turn = 18
    bot._offense_step(game, game.data, {"x": 10, "y": 10})
    assert bot.breached


def test_ram_targets_the_gatehouse_nearest_it_not_the_first_listed():
    game = FakeGame()
    game.data["enemy"]["buildings"] = [{"id": 91, "type": "gatehouse", "x": 80, "y": 150, "health": 100},
                                       {"id": 90, "type": "gatehouse", "x": 78, "y": 79, "health": 100}]
    game.data["units"].append({"id": 40, "type": "battering_ram", "owner": 1, "x": 16, "y": 16})
    bot = make_opponent("siege", player=1)
    bot._offense_step(game, game.data, {"x": 10, "y": 10})
    assert ("attack_building", [40], 90) in game.calls
    assert not any(c[0] == "attack_building" and c[-1] == 91 for c in game.calls)


def test_uncrewed_ram_is_remanned_or_left_alone():
    game = FakeGame()
    game.data["units"] = [u for u in game.data["units"] if u["type"] != "engineer"]
    game.data["units"] += [{"id": 40, "type": "battering_ram", "owner": 1, "x": 16, "y": 16, "crew": 0, "max_crew": 4},
                           {"id": 41, "type": "catapult", "owner": 1, "x": 16, "y": 16, "crew": 2, "max_crew": 2}]
    bot = make_opponent("siege", player=1)
    for turn in range(3):  # no engineers: no refused attack orders, turn after turn
        bot.turn = turn
        bot._offense_step(game, game.data, {"x": 10, "y": 10})
    assert not any(c[0] in ("attack_building", "attack_wall", "man") and c[1] == [40] for c in game.calls)
    assert not any(c[0] == "man" for c in game.calls)
    game.data["units"] += [{"id": i, "owner": 1, "type": "engineer", "x": 15, "y": 15} for i in range(50, 56)]
    bot._sync_pools(bot._own_units(game.data))
    game.calls.clear()
    bot._offense_step(game, game.data, {"x": 10, "y": 10})
    assert [c for c in game.calls if c[0] == "man"] == [("man", [50, 51, 52, 53], 40)]
    game.calls.clear()
    bot._offense_step(game, game.data, {"x": 10, "y": 10})  # the four are still walking to it
    assert not any(c[0] == "man" for c in game.calls)
    game.data["units"] = [u for u in game.data["units"] if u["id"] not in (50, 51, 52, 53)]
    next(u for u in game.data["units"] if u["id"] == 40)["crew"] = 4
    bot._sync_pools(bot._own_units(game.data))
    game.calls.clear()
    bot._offense_step(game, game.data, {"x": 10, "y": 10})
    assert ("attack_building", [40], 90) in game.calls
    assert not any(c[0] == "man" for c in game.calls)


def test_a_ram_short_of_crew_gets_its_missing_engineers_recruited_once():
    # Wolf s2 live: 3 of 4 builders died, the ram spawned with crew 0 and one free engineer was sent;
    # with both engines standing nothing but assassins was bought, so the ram never moved.
    game = FakeGame()
    game.data["units"] = [u for u in game.data["units"] if u["type"] != "engineer"]
    game.data["units"] += [{"id": 40, "type": "battering_ram", "owner": 1, "x": 16, "y": 16, "crew": 0, "max_crew": 4},
                           {"id": 41, "type": "catapult", "owner": 1, "x": 16, "y": 16, "crew": 2, "max_crew": 2},
                           {"id": 4, "owner": 1, "type": "engineer", "x": 16, "y": 16},
                           {"id": 33, "owner": 1, "type": "engineer", "x": 15, "y": 15}]
    game.data["idle_peasants"] = 20
    bot = make_opponent("siege", player=1)
    bot.starting_units_assigned = True
    bot.tent_crews = {"battering_ram": {1, 2, 3, 4}, "catapult": {5, 6}}
    bot.turn = 25
    bot._sync_pools(bot._own_units(game.data))
    bot._offense_step(game, game.data, {"x": 10, "y": 10})
    assert ("man", [33], 40) in game.calls and bot.crew_short == 2
    recruits = []
    for turn in (26, 27, 28):
        bot.turn = turn
        game.calls.clear()
        bot._recruit_step(game, game.data)
        recruits += [c for c in game.calls if c[0] == "recruit" and c[1] == "engineer"]
        bot._offense_step(game, game.data, {"x": 10, "y": 10})  # recruits not out yet: still short 2
    assert recruits == [("recruit", "engineer", 2)]
    game.data["units"] += [{"id": i, "owner": 1, "type": "engineer", "x": 15, "y": 15} for i in (60, 61)]
    bot._sync_pools(bot._own_units(game.data))
    game.calls.clear()
    bot._offense_step(game, game.data, {"x": 10, "y": 10})
    assert [c for c in game.calls if c[0] == "man"] == [("man", [60, 61], 40)] and bot.crew_short == 0


def _siege_bot_at(rev):
    import subprocess
    from pathlib import Path
    import pytest
    try:
        source = subprocess.run(["git", "show", f"{rev}:env/bots/siege_bot.py"], capture_output=True, text=True,
                                check=True, cwd=Path(__file__).resolve().parents[1]).stdout
    except (OSError, subprocess.CalledProcessError):
        pytest.skip(f"git cannot show {rev} (shallow checkout?)")
    module = {"__name__": "env.bots._siege_bot_" + rev, "__package__": "env.bots"}
    exec(compile(source, f"{rev}:env/bots/siege_bot.py", "exec"), module)
    return module["SiegeBot"]


def test_unchanged_without_a_gatehouse_or_a_ram_short_of_crew():
    """Same orders and state as #33 (46458bd) with no enemy gatehouse (Wolf) and no ram short of crew,
    on both sides of the old 6- and 16-turn timers."""
    import copy
    import itertools
    from env.bots.siege_bot import SiegeBot
    Old = _siege_bot_at("46458bd")
    compared = 0
    for gold, idle, ram, catapult, lord, fallen, elapsed, breached, wave in itertools.product(
            (300, 1000), (0, 8), (None, {}, {"crew": 4, "max_crew": 4}), (False, True),
            (False, True), (None, "wall"), (None, 0, 5, 6, 15, 16, 40), (False, True), (10, 26)):
        game = FakeGame()
        game.data.update(gold=gold, idle_peasants=idle)
        units = game.data["units"]
        if ram is not None:
            units.append({"id": 40, "type": "battering_ram", "owner": 1, "x": 16, "y": 16, **ram})
        if catapult:
            units.append({"id": 41, "type": "catapult", "owner": 1, "x": 60, "y": 60})
        if lord:
            units.append({"id": 100, "type": "lord", "owner": 2, "x": 80, "y": 80})
        game.data["enemy"]["buildings"] = []
        if fallen == "wall":
            game.data["enemy"]["walls"] = [[90, 90, 2, "wall"]]
            game.data["view"] = {"rows": [[78, 70, 85]]}
        results = []
        for cls in (Old, SiegeBot):
            g = FakeGame()  # FakeGame's __getattr__ answers __deepcopy__, so copy only its data
            g.data = copy.deepcopy(game.data)
            bot = cls(player=1)
            bot.starting_units_assigned = True
            bot.pools.update(engineers=set(range(1, 7)), home_guard=set(range(10, 16)),
                             assault_wave=set(range(20, 20 + wave)))
            bot.tent_crews = {"battering_ram": {1, 2, 3, 4}}
            bot.breached = breached
            bot.siege_targets = {"walls": {(78, 78)}}
            bot.turn = 50
            bot.siege_engaged_turn = None if elapsed is None else 50 - elapsed
            bot.step(g)
            results.append((g.calls, g.data, bot.breached, bot.siege_targets, bot.tent_crews, bot.pools,
                            bot.siege_engaged_turn, bot.accepted, bot.refused, bot.pending))
        assert results[0] == results[1], (gold, idle, ram, catapult, lord, fallen, elapsed, breached, wave)
        compared += 1
    assert compared == 2688
