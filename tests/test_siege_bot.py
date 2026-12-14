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
    assert bot.siege_targets["gates"] and bot.gate_watch["drop"] == 51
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


def test_the_first_drop_after_targeting_counts():
    game = _engines_game()
    bot = make_opponent("siege", player=1)
    bot.siege_engaged_turn = 0  # targeted at 100 on turn 0, 90 from turn 1 on: the ram stalled at once
    assert _hold(bot, game, range(0, 60), lambda t: 100 if t == 0 else 90) == 1 + bot.GATE_STALL_TURNS


def test_a_new_target_resets_the_drop_clock_but_not_the_cap():
    game = _engines_game()
    bot = make_opponent("siege", player=1)
    bot.siege_engaged_turn = 0
    assert _hold(bot, game, range(0, 3), lambda t: 100 if t < 2 else 80) is None  # gate 90 drops on turn 2
    assert {k: bot.gate_watch[k] for k in ("id", "health", "drop")} == {"id": 90, "health": 80, "drop": 2}
    # Turn 3: a nearer gate 91 appears; the ram switches to it at full health and works on it for a while.
    game.data["enemy"]["buildings"].append({"id": 91, "type": "gatehouse", "x": 20, "y": 20, "health": 100})
    assert _hold(bot, game, range(3, 2 + bot.GATE_STALL_TURNS + 10)) is None
    assert bot.gate_watch["id"] == 91 and bot.gate_watch["drop"] is None
    assert _hold(bot, game, range(2 + bot.GATE_STALL_TURNS + 10, 100)) == bot.GATE_HOLD_CAP


def test_a_targeted_wall_seen_gone_still_releases_the_wave_with_a_gate_up():
    # Fourth release condition, kept from #33: a hole in the wall is a way in even while the gate stands.
    game = _engines_game()
    bot = make_opponent("siege", player=1)
    bot.siege_engaged_turn = 0
    assert _hold(bot, game, [1], lambda t: 100) is None
    bot.siege_targets["walls"] = {(70, 70)}
    game.data["view"] = {"rows": [[70, 60, 80]]}
    assert _hold(bot, game, [2], lambda t: 100) == 2


def test_malformed_gate_observations_are_no_information():
    import copy
    keep = {"x": 10, "y": 10}
    cases = {
        "no buildings field": lambda e: e.pop("buildings"),
        "buildings None": lambda e: e.update(buildings=None),
        "garbled list": lambda e: e.update(buildings=["gate", None, 7]),
        "health False": lambda e: e["buildings"][0].update(health=False),
        "health None": lambda e: e["buildings"][0].update(health=None),
        "health missing": lambda e: e["buildings"][0].pop("health"),
        "health text": lambda e: e["buildings"][0].update(health="0"),
        "gate missing x": lambda e: e["buildings"][0].pop("x"),
        "enemy not a dict": None,
    }
    for name, spoil in cases.items():
        game = _engines_game()
        bot = make_opponent("siege", player=1)
        bot.siege_engaged_turn = 0
        assert _hold(bot, game, [0]) is None, name  # the ram targets gate 90 at (78, 79)
        game.data["view"] = {"rows": [[79, 70, 85]]}  # the gate's tile is in view
        if spoil is None:
            game.data["enemy"] = ["garbled"]
        else:
            spoil(game.data["enemy"])
        snapshot = copy.deepcopy(game.data)
        assert _hold(bot, game, range(1, 100)) == bot.GATE_HOLD_CAP, name
        assert game.data == snapshot, name


def test_a_building_without_an_id_is_never_targeted_and_shows_nothing_gone():
    # Delta review 1, finding 1.
    game = _engines_game()
    bot = make_opponent("siege", player=1)
    bot.siege_engaged_turn = 0
    assert _hold(bot, game, [0]) is None  # the ram targets gate 90 at (78, 79)
    game.data["view"] = {"rows": [[79, 70, 85]]}
    game.data["enemy"]["buildings"][0].pop("id")  # the gate's record lost its id
    assert _hold(bot, game, range(1, 3)) is None
    assert not any(c[0] == "attack_building" and c[-1] is None for c in game.calls)
    game.data["enemy"]["buildings"] = [{}]  # a record with nothing in it
    assert _hold(bot, game, range(3, 100)) == bot.GATE_HOLD_CAP
    # Same for walls: walls=None after a wall was targeted is no hole.
    game = _engines_game(gate=False)
    bot = make_opponent("siege", player=1)
    bot.siege_targets["walls"] = {(78, 78)}
    game.data["view"] = {"rows": [[78, 70, 85]]}
    game.data["enemy"]["walls"] = None
    bot._offense_step(game, game.data, {"x": 10, "y": 10})
    assert not bot.breached


def test_a_lost_reading_after_a_drop_is_no_stall():
    # Delta review 1, finding 2: 100 at targeting, 90 on turn 1, then no usable reading at all.
    for spoil in (lambda e: e.pop("buildings", None), lambda e: e["buildings"][0].update(health=None)):
        game = _engines_game()
        bot = make_opponent("siege", player=1)
        bot.siege_engaged_turn = 0
        assert _hold(bot, game, [0, 1], lambda t: 100 if t == 0 else 90) is None
        assert bot.gate_watch["drop"] == 1
        spoil(game.data["enemy"])
        assert _hold(bot, game, range(2, 100)) == bot.GATE_HOLD_CAP


def test_turns_without_a_reading_do_not_count_toward_a_stall():
    # Delta review 2, finding 1: 100, 90, three turns with no reading, then 90 again.
    game = _engines_game()
    bot = make_opponent("siege", player=1)
    bot.siege_engaged_turn = 0
    shown = {0: 100, 1: 90, 2: None, 3: None, 4: None}
    assert _hold(bot, game, range(0, 100), lambda t: shown.get(t, 90)) == 8  # readings on 5, 6, 7, 8


def test_malformed_wall_and_gate_records_neither_crash_nor_breach():
    # Delta review 2, finding 2: after a wall and the gate were targeted.
    for walls in ([[None, 78, 2, "wall"]], 42, [[75, 78, None, "wall"]], [[78, 78, None, "wall"]], [[78.0, 78, 2, "wall"]], "x"):
        game = _engines_game()
        bot = make_opponent("siege", player=1)
        bot.siege_engaged_turn = 0
        bot.siege_targets["walls"] = {(78, 78)}
        assert _hold(bot, game, [0]) is None and bot.gate_watch["id"] == 90
        game.data["view"] = {"rows": [[78, 70, 85], [79, 70, 85]]}  # the wall and gate tiles are in view
        game.data["enemy"]["walls"] = walls
        assert _hold(bot, game, [1]) is None, walls
    # A float id is not the watched gate, so it can't show it fallen.
    game = _engines_game()
    bot = make_opponent("siege", player=1)
    bot.siege_engaged_turn = 0
    assert _hold(bot, game, [0]) is None
    game.data["enemy"]["buildings"] = [{"id": 90.0, "type": "gatehouse", "x": 78, "y": 79, "health": 0}]
    assert _hold(bot, game, [1]) is None


def test_only_the_current_target_falling_releases_the_wave():
    # Delta review 1, finding 3: gate 90 is hit, the ram switches to nearer gate 91, then 90 vanishes in view.
    game = _engines_game()
    bot = make_opponent("siege", player=1)
    bot.siege_engaged_turn = 0
    assert _hold(bot, game, range(0, 3), lambda t: 100 if t < 2 else 80) is None
    game.data["enemy"]["buildings"].append({"id": 91, "type": "gatehouse", "x": 20, "y": 20, "health": 100})
    assert _hold(bot, game, [3]) is None and bot.gate_watch["id"] == 91
    game.data["enemy"]["buildings"] = [b for b in game.data["enemy"]["buildings"] if b["id"] != 90]
    game.data["view"] = {"rows": [[79, 70, 85]]}  # gate 90's tile is in view and it is gone
    assert _hold(bot, game, range(4, 100)) == bot.GATE_HOLD_CAP
    # Gate 91 itself falling does release it.
    bot = make_opponent("siege", player=1)
    bot.siege_engaged_turn = 0
    game = _engines_game()
    game.data["enemy"]["buildings"] = [{"id": 91, "type": "gatehouse", "x": 20, "y": 20, "health": 100}]
    assert _hold(bot, game, [0]) is None
    game.data["enemy"]["buildings"][0]["health"] = 0
    assert _hold(bot, game, [1]) == 1


def test_an_empty_ram_without_max_crew_does_not_crash():
    game, bot = _empty_ram_game(gold=1000)
    game.data["units"][-2]["max_crew"] = None
    _run(game, bot, 3)
    assert [c for c in game.calls if c[0] == "recruit" and c[1] == "engineer"] == [("recruit", "engineer", 4)]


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


def _empty_ram_game(gold, gate=True):
    """Both engines stand, the ram is empty and no engineer is free; recruits never show up."""
    game = FakeGame()
    game.data["units"] = [u for u in game.data["units"] if u["type"] != "engineer"]
    game.data["units"] += [{"id": 40, "type": "battering_ram", "owner": 1, "x": 16, "y": 16, "crew": 0, "max_crew": 4},
                           {"id": 41, "type": "catapult", "owner": 1, "x": 16, "y": 16, "crew": 2, "max_crew": 2}]
    game.data.update(gold=gold, idle_peasants=20)
    if not gate:
        game.data["enemy"]["buildings"] = []
    bot = make_opponent("siege", player=1)
    bot.starting_units_assigned = True
    return game, bot


def _run(game, bot, turns):
    for turn in range(turns):
        bot.turn = turn
        game.data["idle_peasants"] = 20
        bot.step(game)
        bot.resolved({"results": [{"ok": True} for _ in bot.pending]})


def _full_wave(game):
    game.data["units"] += [{"id": i, "owner": 1, "type": "assassin", "x": 15, "y": 15} for i in range(200, 216)]


def test_an_empty_ram_gets_its_whole_crew_bought_once_above_the_reserve():
    game, bot = _empty_ram_game(gold=400)
    _full_wave(game)  # 26 assassins: nothing else to buy
    _run(game, bot, 12)  # four cooldown windows of the old 2-turn guard; the recruits never arrive
    assert [c for c in game.calls if c[0] == "recruit"] == [("recruit", "engineer", 4)] and bot.crew_bought == {40}
    assert game.data["gold"] == 280  # once, and the 250 reserve is untouched


def test_a_crew_purchase_never_dips_into_the_assassin_reserve():
    game, bot = _empty_ram_game(gold=360)  # 4 engineers would leave 240 < RESERVE
    _full_wave(game)
    _run(game, bot, 12)
    assert not any(c[0] == "recruit" for c in game.calls) and game.data["gold"] == 360
    assert not bot.crew_bought
    game, bot = _empty_ram_game(gold=400)  # wave not full: crew from gold above the reserve, the 250 reserve buys assassins
    _run(game, bot, 12)
    assert [c for c in game.calls if c[0] == "recruit"] == [("recruit", "engineer", 4), ("recruit", "assassin", 4)]


def test_a_crew_purchase_uses_this_turns_crew_not_last_turns():
    # Delta review 1, finding 4: empty on turn 0, crewed 4/4 on turn 1 -> no purchase.
    game, bot = _empty_ram_game(gold=400)
    _full_wave(game)
    game.data["gold"] = 200  # turn 0: the shortfall is seen but not affordable
    _run(game, bot, 1)
    game.data["gold"] = 400
    next(u for u in game.data["units"] if u["id"] == 40)["crew"] = 4
    game.calls.clear()
    _run(game, bot, 6)
    assert not any(c[0] == "recruit" for c in game.calls) and game.data["gold"] == 400
    # Four free engineers arrive instead: they are sent, and none are bought.
    game, bot = _empty_ram_game(gold=200)
    _full_wave(game)
    _run(game, bot, 1)
    game.data["gold"] = 400
    game.data["units"] += [{"id": i, "owner": 1, "type": "engineer", "x": 15, "y": 15} for i in (60, 61, 62, 63)]
    game.calls.clear()
    _run(game, bot, 1)
    assert [c for c in game.calls if c[0] in ("recruit", "man")] == [("man", [60, 61, 62, 63], 40)]


def test_a_ram_with_some_crew_walking_gets_only_the_rest_once():
    # Wolf s2-like: one builder still walking to the ram, one free engineer sent, two bought once.
    game, bot = _empty_ram_game(gold=1000)
    game.data["units"] += [{"id": 4, "owner": 1, "type": "engineer", "x": 16, "y": 16},
                           {"id": 33, "owner": 1, "type": "engineer", "x": 15, "y": 15}]
    bot.tent_crews = {"battering_ram": {1, 2, 3, 4}, "catapult": {5, 6}}
    _run(game, bot, 8)
    assert [c for c in game.calls if c[0] == "man"] == [("man", [33], 40)]
    assert [c for c in game.calls if c[0] == "recruit" and c[1] == "engineer"] == [("recruit", "engineer", 2)]
    game.data["units"] += [{"id": i, "owner": 1, "type": "engineer", "x": 15, "y": 15} for i in (60, 61)]
    game.calls.clear()
    _run(game, bot, 1)
    assert [c for c in game.calls if c[0] == "man"] == [("man", [60, 61], 40)]


def test_no_gatehouse_means_no_recrew_and_no_crew_guard():
    # Wolf: decision 2026-12-14, #33 exactly. The empty ram is still ordered (the bridge refuses it).
    game, bot = _empty_ram_game(gold=400, gate=False)
    _run(game, bot, 6)
    assert not any(c[0] == "man" or (c[0] == "recruit" and c[1] == "engineer") for c in game.calls)
    assert ("attack_wall", [40], 78, 78) in game.calls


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


def test_unchanged_without_a_gatehouse():
    """Same orders and state as #33 (46458bd) with no enemy gatehouse (Wolf), including empty and
    short-crewed rams, with 10- and 26-assassin waves on both sides of the old 6- and 16-turn timers."""
    import copy
    import itertools
    from env.bots.siege_bot import SiegeBot
    Old = _siege_bot_at("46458bd")
    import collections
    outcome = collections.defaultdict(list)
    compared = 0
    for gold, idle, ram, catapult, lord, fallen, elapsed, breached, wave in itertools.product(
            (300, 1000), (0, 8), (None, {}, {"crew": 4, "max_crew": 4}, {"crew": 0, "max_crew": 4},
                                  {"crew": 2, "max_crew": 4}), (False, True),
            (False, True), (None, "wall"), (None, 0, 5, 6, 15, 16, 40), (False, True), (10, 26)):
        game = FakeGame()
        game.data.update(gold=gold, idle_peasants=idle)
        units = [u for u in game.data["units"] if u["type"] != "assassin"]
        units += [{"id": i, "owner": 1, "type": "assassin", "x": 15, "y": 15} for i in range(200, 200 + wave)]
        game.data["units"] = units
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
                             assault_wave=set(range(200, 200 + wave)))
            bot.tent_crews = {"battering_ram": {1, 2, 3, 4}}
            bot.breached = breached
            bot.siege_targets = {"walls": {(78, 78)}}
            bot.turn = 50
            bot.siege_engaged_turn = None if elapsed is None else 50 - elapsed
            bot.step(g)
            assert len(bot.pools["assault_wave"]) == wave  # the wave size survives the pool sync
            results.append((g.calls, g.data, bot.breached, bot.siege_targets, bot.tent_crews, bot.pools,
                            bot.siege_engaged_turn, bot.accepted, bot.refused, bot.pending))
        assert results[0] == results[1], (gold, idle, ram, catapult, lord, fallen, elapsed, breached, wave)
        outcome[(gold, idle, str(ram), catapult, lord, fallen, elapsed, breached)].append(results[1][2])
        compared += 1
    assert compared == 4480
    # The two wave sizes are really different cases: with both engines up, 26 leaves at 6 turns, 10 waits for 16.
    assert sum(a != b for a, b in outcome.values()) > 0


def test_unchanged_without_a_gatehouse_over_a_whole_siege():
    """Turn by turn for 70 turns, an empty and a crewed ram on a gate-free map play exactly like #33."""
    import copy
    from env.bots.siege_bot import SiegeBot
    Old = _siege_bot_at("46458bd")
    for ram in ({"crew": 0, "max_crew": 4}, {"crew": 4, "max_crew": 4}):
        runs = []
        for cls in (Old, SiegeBot):
            game = FakeGame()
            game.data["enemy"]["buildings"] = []
            game.data["units"] = [u for u in game.data["units"] if u["type"] != "engineer"]
            game.data["units"] += [{"id": 40, "type": "battering_ram", "owner": 1, "x": 16, "y": 16, **ram},
                                   {"id": 41, "type": "catapult", "owner": 1, "x": 60, "y": 60},
                                   {"id": 100, "type": "lord", "owner": 2, "x": 80, "y": 80}]
            game.data.update(gold=700, idle_peasants=20)
            bot = cls(player=1)
            bot.starting_units_assigned = True
            log = []
            for turn in range(70):
                bot.turn = turn
                game.data["idle_peasants"] = 20
                game.calls.clear()
                bot.step(game)
                bot.resolved({"results": [{"ok": True} for _ in bot.pending]})
                log.append((list(game.calls), bot.breached, bot.siege_engaged_turn, copy.deepcopy(bot.pools)))
            runs.append(log)
        assert runs[0] == runs[1], ram
