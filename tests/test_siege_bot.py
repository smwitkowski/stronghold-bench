import itertools
import math

import pytest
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
    game.data["units"] += [{"id": 40, "type": "battering_ram", "owner": 1, "x": 16, "y": 16, "crew": 4, "max_crew": 4},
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


def test_nan_infinite_or_negative_health_is_no_reading():
    # PR #39 review, finding 5: these used to count toward a stall (or as a drop) and released on turn 5 or 6.
    for bad in (float("nan"), float("inf"), -1):
        game = _engines_game()
        bot = make_opponent("siege", player=1)
        bot.siege_engaged_turn = 0
        assert _hold(bot, game, range(0, 100), lambda t: {0: 100, 1: 90}.get(t, bad)) == bot.GATE_HOLD_CAP, bad
        assert bot.gate_watch["health"] == 90


def test_a_huge_integer_health_does_not_crash():
    # PR #39 delta review 1, finding 1: 10**309 overflowed math.isfinite, first on targeting, then on the watched gate.
    # It is a real (if absurd) reading, so the drop back to 100 starts the stall clock, as on b136e09.
    for huge_turn, release in ((0, 5), (2, 7)):
        game = _engines_game()
        bot = make_opponent("siege", player=1)
        bot.siege_engaged_turn = 0
        assert _hold(bot, game, range(0, 100), lambda t: 10 ** 309 if t == huge_turn else 100) == release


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


@pytest.fixture
def v4_geometry(monkeypatch):
    """The staging-mechanics tests marked with this were written for #39/#40's 25-tile shot range: the fake's point
    is (60, 61), 25 tiles back, and v4's start trigger there was 25 + 80 = 105 tiles. They test the mechanics, not
    the shipped constants (test_the_shipped_staging_geometry covers those), so they pin that geometry, which also
    keeps their points equal to #39's in the comparisons against 5c40207."""
    from env.bots.siege_bot import SiegeBot
    monkeypatch.setattr(SiegeBot, "SHOT_RANGE", 25)
    monkeypatch.setattr(SiegeBot, "STAGE_TRIGGER", 105)


# Staging: while the wave is held for a gate, it waits near that gate instead of at home.
KEEP = {"x": 10, "y": 10}
WAVE = list(range(20, 30))


def _staging_game():
    game = _engines_game()  # gate 90 at (78, 79), keep at (10, 10), assassins 20-29 at home (15, 15)
    bot = make_opponent("siege", player=1)
    bot.pools["assault_wave"] = set(WAVE)
    bot.siege_engaged_turn = 0
    return game, bot


def _hit(game, bot, turn):
    """The ram is at work on gate 90: the bot is taken to have targeted it at full health before the first turn,
    and it shows 99 - turn, one less every turn, so the wave stages at once and nothing stalls before the cap."""
    enemy = game.data.get("enemy")
    buildings = enemy.get("buildings") if isinstance(enemy, dict) else None
    gate = buildings[0] if buildings and isinstance(buildings[0], dict) and buildings[0].get("id") == 90 else None
    if gate is None:
        return
    if bot.gate_watch is None:
        bot.gate_watch = {"id": 90, "x": gate.get("x"), "y": gate.get("y"), "health": 100,
                          "drop": None, "readings": 0, "seen": None}
    gate["health"] = 99 - turn


def _ram_at(game, distance):
    """Put ram 40 `distance` tiles south of gate 90 (78, 79). The fake's staging distance is 25, so staging may start
    once it is within 25 + STAGE_LEAD = 105 tiles."""
    next(u for u in game.data["units"] if u["id"] == 40).update(x=78, y=79 + distance)


def _spaced(moves, retry=4):
    """Consecutive staging moves ({turn: [move]}) to the same point are at least `retry` turns apart."""
    turns = sorted(moves)
    return all(b - a >= retry for a, b in zip(turns, turns[1:]) if moves[a][0][2:] == moves[b][0][2:])


def _staged(game, bot, turns, each=None, engaged=True):
    """Offense steps with a fresh 12-order budget; each(turn) edits the game first, after _hit if engaged.
    Returns {turn: calls}."""
    log = {}
    for turn in turns:
        if engaged:
            _hit(game, bot, turn)
        if each:
            each(turn)
        bot.turn, bot._orders_left = turn, 12
        game.calls.clear()
        bot._offense_step(game, game.data, KEEP)
        log[turn] = list(game.calls)
    return log


def _wave_moves(calls):
    return [c for c in calls if c[0] == "move" and c[1] != [41]]  # 41 is the catapult


def _moves_by_turn(log):
    return {t: _wave_moves(calls) for t, calls in log.items() if _wave_moves(calls)}


@pytest.mark.usefixtures("v4_geometry")
def test_the_held_wave_stages_on_the_home_side_of_the_gate_out_of_shot():
    from env.bots.stronghold_bot import _dist2
    cases = [(None, (60, 61)),
             ({"id": 95, "type": "lookout_tower", "owner": 2, "x": 62, "y": 63, "health": 100}, (43, 43)),
             ({"id": 300, "type": "archer", "owner": 2, "x": 62, "y": 63}, (43, 43)),
             ({"id": 301, "type": "archer", "owner": 1, "x": 62, "y": 63}, (60, 61))]  # our own archer is no threat
    for threat, point in cases:
        game, bot = _staging_game()
        if threat:
            (game.data["enemy"]["buildings"] if "health" in threat else game.data["units"]).append(threat)
        assert _wave_moves(_staged(game, bot, [0])[0]) == [("move", WAVE, *point)], threat
        # Out of the gatehouse's reach (and the threat's), nearer the gate than home, on the gate-keep line.
        assert _dist2(*point, 78, 79) > bot.SHOT_RANGE ** 2 and _dist2(*point, 10, 10) < _dist2(78, 79, 10, 10)
        assert abs((78 - 10) * (point[1] - 10) - (79 - 10) * (point[0] - 10)) <= 2 * 97
        if threat and threat["owner"] == 2:
            assert _dist2(*point, 62, 63) > bot.SHOT_RANGE ** 2
    # A threat that leaves the camera doesn't pull the wave back in; one that comes into view pushes it out.
    game, bot = _staging_game()
    game.data["enemy"]["buildings"].append(cases[1][0])
    _staged(game, bot, [0])
    game.data["enemy"]["buildings"].pop()
    assert not _moves_by_turn(_staged(game, bot, range(1, 4)))
    game, bot = _staging_game()
    _staged(game, bot, [0])
    game.data["enemy"]["buildings"].append(cases[1][0])
    assert _moves_by_turn(_staged(game, bot, range(1, 4))) == {1: [("move", WAVE, 43, 43)]}


@pytest.mark.usefixtures("v4_geometry")
def test_staging_is_ordered_once_while_the_wave_walks_there_and_waits():
    game, bot = _staging_game()
    bot.turn, bot._orders_left = 0, 0  # the slice's order cap is spent: nothing is recorded, the next turn retries
    bot._offense_step(game, game.data, KEEP)
    assert not _wave_moves(game.calls) and bot.staging is None

    def walk(turn):  # 4 tiles a turn toward (60, 61), then wait there
        for u in game.data["units"]:
            if u["id"] in WAVE:
                u.update(x=min(60, u["x"] + 4), y=min(61, u["y"] + 4))
    assert _moves_by_turn(_staged(game, bot, range(1, 47), each=walk)) == {1: [("move", WAVE, 60, 61)]}


@pytest.mark.usefixtures("v4_geometry")
def test_strays_get_the_order_again_at_most_every_few_turns_and_a_new_target_moves_the_whole_wave():
    game, bot = _staging_game()
    unit = {u["id"]: u for u in game.data["units"]}
    _staged(game, bot, [0])
    for i in range(21, 30):
        unit[i].update(x=60, y=61)  # nine arrive; 20 stands at home
    assert _moves_by_turn(_staged(game, bot, range(1, 10))) == {4: [("move", [20], 60, 61)], 8: [("move", [20], 60, 61)]}

    def drift(turn):
        unit[20]["x"] += 1  # 20 walks now: left alone
        unit[21].update(x=75, y=75)  # 21 was pushed off the point and stands there
    assert _moves_by_turn(_staged(game, bot, range(10, 14), each=drift)) == {12: [("move", [21], 60, 61)]}
    # The ram (16, 16) switches to a nearer gate, 20 tiles from it: the whole wave goes to that gate's point at once.
    game.data["enemy"]["buildings"].append({"id": 91, "type": "gatehouse", "x": 30, "y": 30, "health": 100})
    assert _moves_by_turn(_staged(game, bot, [14, 15])) == {14: [("move", WAVE, 12, 12)]}
    assert bot.gate_watch["id"] == 91 and bot.staging["gate"] == 91


@pytest.mark.usefixtures("v4_geometry")
def test_the_staged_wave_attacks_the_lord_from_the_point_on_release():
    # Saladin s1 live: engaged 15, the gate shows 100 until 46, then drops every turn and falls at 52. The ram
    # walks 180 tiles in from 15 at 6 a turn. The wave stays home until the ram is within 105 tiles (turn 28),
    # not from 15 as on #39.
    game, bot = _staging_game()
    game.data["units"].append({"id": 100, "type": "lord", "owner": 2, "x": 80, "y": 80})
    bot.siege_engaged_turn = 15
    shown = {46: 90, 47: 80, 48: 60, 49: 40, 50: 30, 51: 20}

    def hold(turn):
        game.data["enemy"]["buildings"][0]["health"] = shown.get(turn, 100)
        _ram_at(game, max(6, 180 - 6 * (turn - 15)))
        if turn > 28:
            for u in game.data["units"]:
                if u["id"] in WAVE:
                    u.update(x=60, y=61)
    assert _moves_by_turn(_staged(game, bot, range(15, 52), each=hold, engaged=False)) == {28: [("move", WAVE, 60, 61)]}
    assert not bot.breached
    game.data["enemy"]["buildings"] = []
    game.data["view"] = {"rows": [[79, 70, 85]]}
    calls = _staged(game, bot, [52])[52]
    assert bot.breached and ("attack", WAVE, 100) in calls and not _wave_moves(calls)


@pytest.mark.usefixtures("v4_geometry")
def test_malformed_positions_and_threats_never_count():
    def unit(data, uid):
        return next(u for u in data["units"] if u["id"] == uid)
    cases = {
        "unit x None": lambda d: unit(d, 20).update(x=None),
        "unit x text": lambda d: unit(d, 20).update(x="15"),
        "unit x bool": lambda d: unit(d, 20).update(x=True),
        "unit y missing": lambda d: unit(d, 20).pop("y"),
        "tower x text": lambda d: d["enemy"]["buildings"].append({"id": 95, "type": "lookout_tower", "x": "62", "y": 63}),
        "tower no y": lambda d: d["enemy"]["buildings"].append({"id": 95, "type": "round_tower", "x": 62}),
        "archer x None": lambda d: d["units"].append({"id": 300, "type": "archer", "owner": 2, "x": None, "y": 63}),
        "enemy buildings garbled": lambda d: d["enemy"]["buildings"].extend(["junk", None]),
        "enemy not a dict": lambda d: d.update(enemy=["garbled"]),
    }
    for name, spoil in cases.items():
        game, bot = _staging_game()
        _staged(game, bot, [0])
        spoil(game.data)
        log, release = {}, None
        for turn in range(1, 100):
            log.update(_staged(game, bot, [turn]))
            release = turn if release is None and bot.breached else release
        held = {t: m for t, m in _moves_by_turn(log).items() if t < release}
        # The point never moves; unit 20 is re-ordered as a stray only when its position is usable;
        # the re-issues keep their 4-turn spacing and the cap still releases the wave at 48.
        assert all(m[0][2:] == (60, 61) for m in held.values()), name
        assert all((20 in m[0][1]) != name.startswith("unit") for m in held.values()), name
        assert sorted(held) == list(range(4, bot.GATE_HOLD_CAP, 4)), name
        assert release == bot.GATE_HOLD_CAP, name


@pytest.mark.usefixtures("v4_geometry")
def test_staging_waits_for_the_ram_and_changes_nothing_else_against_pr39():
    """Whole sieges by full steps against #39 (5c40207), which staged from the first ram order: the same orders
    apart from the held wave's moves, the same release turn, and staging moves only from the first turn the ram is
    within 105 tiles of the gate (25 + STAGE_LEAD; turn 19 when it walks in 5 a turn from 200) or, for a ram parked
    200 tiles out, the first turn the gate is seen dropping, to the same point. Gate profiles: one that falls, one
    that stalls, one never seen dropping and a reading lost after a drop."""
    Old = _siege_bot_at("5c40207")
    from env.bots.siege_bot import SiegeBot
    falls = {36: 90, 37: 80, 38: 60, 39: 40, 40: 30, 41: 20}  # engaged at 0, so the fall comes before the cap
    profiles = {"falls at 42": (lambda t: falls.get(t, 100), 42, 36, 42),
                "stalls": (lambda t: 100 if t < 30 else 80, None, 30, 34),
                "never drops": (lambda t: 100, None, None, SiegeBot.GATE_HOLD_CAP),
                "reading lost": (lambda t: 100 if t < 20 else (90 if t < 22 else None), None, 20,
                                 SiegeBot.GATE_HOLD_CAP)}
    rams = {"walks in": (lambda t: max(6, 200 - 5 * t), lambda drop: 19),
            "parked far": (lambda t: 200, lambda drop: drop)}
    for (name, (health, gone, drop, release)), (mode, (distance, start)) in itertools.product(profiles.items(), rams.items()):
        runs, staged = [], []
        for cls in (Old, SiegeBot):
            game = _engines_game()
            game.data["units"].append({"id": 100, "type": "lord", "owner": 2, "x": 80, "y": 80})
            bot = cls(player=1)
            bot.starting_units_assigned = True
            log, moves = [], {}
            for turn in range(70):
                if gone is not None and turn >= gone:
                    game.data["enemy"]["buildings"] = []
                    game.data["view"] = {"rows": [[79, 70, 85]]}
                else:
                    game.data["enemy"]["buildings"][0]["health"] = health(turn)
                _ram_at(game, distance(turn))
                bot.turn = turn
                game.calls.clear()
                bot.step(game)
                bot.resolved({"results": [{"ok": True} for _ in bot.pending]})
                staging = [] if bot.breached else _wave_moves(game.calls)
                if staging:
                    moves[turn] = staging
                log.append(([c for c in game.calls if c not in staging], bot.breached))
            runs.append((log, bot.gate_watch, bot.crew_bought, bot.pools))
            staged.append(moves)
        case = (name, mode)
        assert runs[0] == runs[1], case
        assert [b for _, b in runs[1][0]].index(True) == release, case
        old, new = staged
        assert min(old) == 0 < release, case  # #39 sent the wave off with the ram's first order (engaged at 0)
        first = start(drop)
        if first is None:
            assert not new, case
        else:
            assert min(new) == first and new[first] == [("move", WAVE, 60, 61)], case
            assert len(new) <= len(old) and _spaced(new), case  # never more often, never closer than 4 at a point
            assert {m[0][2:] for m in [*old.values(), *new.values()]} == {(60, 61)}, case


@pytest.mark.usefixtures("v4_geometry")
def test_no_staging_before_a_usable_ram_is_near_or_the_gate_drops():
    """The ram targets gate 90 and stays 200 tiles out, or its position is unusable, and the bot never reads a lower
    health for the gate: the wave is never staged and the 48-turn cap still releases it. Missing or malformed health
    data, a gate first seen already damaged, a gate record without an id (never targeted), a ram position that isn't
    a finite number on the map, and an uncrewed ram beside the gate all count as nothing."""
    def gate(d):
        return d["enemy"]["buildings"][0]

    def ram(d):
        return next(u for u in d["units"] if u["id"] == 40)
    far = lambda d, t: ram(d).update(x=78, y=279)
    cases = {
        "full health": far,
        "first seen damaged, no further drop": lambda d, t: (far(d, t), gate(d).update(health=60)),
        "health None": lambda d, t: (far(d, t), gate(d).update(health=None if t else 100)),
        "health False": lambda d, t: (far(d, t), gate(d).update(health=False if t else 100)),
        "health text": lambda d, t: (far(d, t), gate(d).update(health="0" if t else 100)),
        "health NaN": lambda d, t: (far(d, t), gate(d).update(health=float("nan") if t else 100)),
        "health -inf": lambda d, t: (far(d, t), gate(d).update(health=-math.inf if t else 100)),
        "health negative": lambda d, t: (far(d, t), gate(d).update(health=-5 if t else 100)),
        "health missing": lambda d, t: (far(d, t), gate(d).pop("health", None) if t else None),
        "buildings missing": lambda d, t: (far(d, t), d["enemy"].pop("buildings", None) if t else None),
        "buildings None": lambda d, t: (far(d, t), d["enemy"].update(buildings=None) if t else None),
        "enemy not a dict": lambda d, t: (far(d, t), d.update(enemy=["garbled"]) if t else None),
        "gate without an id": lambda d, t: (far(d, t), gate(d).pop("id", None)),
        # Ram positions the bot can't use (the existing gate choice already tolerates these): never "near".
        "ram x NaN": lambda d, t: ram(d).update(x=float("nan"), y=80),
        "ram y inf": lambda d, t: ram(d).update(x=78, y=math.inf),
        "ram x negative": lambda d, t: ram(d).update(x=-5, y=80),
        "ram y off the map": lambda d, t: ram(d).update(x=78, y=400),
        "ram x bool": lambda d, t: ram(d).update(x=True, y=80),
        "uncrewed ram beside the gate": lambda d, t: (far(d, t), d["units"].append(
            {"id": 42, "type": "battering_ram", "owner": 1, "x": 78, "y": 82, "crew": 0, "max_crew": 4})
            if t == 0 else None),
    }
    for name, spoil in cases.items():
        game, bot = _lord_game()
        log = _steps(game, bot, range(0, 60), each=lambda t: spoil(game.data, t), engaged=False)
        release = min(t for t, calls in log.items() if ("attack", WAVE, 100) in calls)
        assert not {t: m for t, m in _moves_by_turn(log).items() if t < release}, name
        if name == "gate without an id":  # never targeted, so no gate to wait for: the #33 timer (wave not full)
            assert release == bot.SIEGE_ENGAGEMENT_TURNS + bot.ARMED_WAVE_WAIT and not bot.siege_targets.get("gates")
        else:
            assert release == bot.GATE_HOLD_CAP and bot.siege_targets["gates"], name  # the ram did target the gate
    # Control: the same far ram walked in to 100 tiles stages the whole wave on that turn, gate still at full health.
    game, bot = _lord_game()
    log = _steps(game, bot, range(0, 10), each=lambda t: _ram_at(game, 200 if t < 6 else 100), engaged=False)
    moves = _moves_by_turn(log)
    assert min(moves) == 6 and moves[6] == [("move", WAVE, 60, 61)]


# Astra's review of #39 (69c72a9): full steps on _engines_game with the enemy lord at (80, 80).
def _lord_game():
    game = _engines_game()
    game.data["units"].append({"id": 100, "type": "lord", "owner": 2, "x": 80, "y": 80})
    bot = make_opponent("siege", player=1)
    bot.starting_units_assigned = True
    return game, bot


def _steps(game, bot, turns, each=None, engaged=True):
    """Full steps; each(turn) edits the game first, after _hit if engaged. Returns {turn: calls}."""
    log = {}
    for turn in turns:
        if engaged:
            _hit(game, bot, turn)
        if each:
            each(turn)
        bot.turn = turn
        game.calls.clear()
        bot.step(game)
        bot.resolved({"results": [{"ok": True} for _ in bot.pending]})
        log[turn] = list(game.calls)
    return log


@pytest.mark.usefixtures("v4_geometry")
def test_a_reused_staging_distance_is_checked_against_the_threats_in_view():
    # Finding 1: keep (100, 200), gate (200, 200); an archer at (180, 200) on turn 0, at (155, 224) from turn 1.
    from env.bots.stronghold_bot import _dist2
    game, bot = _lord_game()
    game.data["buildings"][0].update(x=100, y=200)
    game.data["enemy"]["buildings"][0].update(x=200, y=200)
    next(u for u in game.data["units"] if u["id"] == 40).update(x=190, y=210)  # the ram is at the gate
    archer = {"id": 300, "type": "archer", "owner": 2, "x": 180, "y": 200}
    game.data["units"].append(archer)
    assert _moves_by_turn(_steps(game, bot, [0])) == {0: [("move", WAVE, 150, 200)]}
    archer.update(x=155, y=224)  # (150, 200) is 24.52 tiles from it; (145, 200), 55 back, is 26
    moves = _moves_by_turn(_steps(game, bot, range(1, 4)))  # the fake never walks them, so stray retries start at 5
    assert moves == {1: [("move", WAVE, 145, 200)]}
    assert _dist2(145, 200, 155, 224) > bot.SHOT_RANGE ** 2
    # With no clear step the fallback is the step with the most room, not simply the furthest one.
    game, bot = _staging_game()
    game.data["units"].append({"id": 301, "type": "archer", "owner": 2, "x": 50, "y": 50})
    (point,) = [m[0][2:] for m in _moves_by_turn(_staged(game, bot, [0])).values()]
    assert point != (36, 36) and _dist2(*point, 50, 50) > _dist2(36, 36, 50, 50)


@pytest.mark.usefixtures("v4_geometry")
def test_grouped_enemy_archers_are_threats():
    # Finding 2: past 100 units the bridge lists own units in unit_groups and enemies past the first 40 in
    # enemy.unit_groups (by 8x8 cell, at the centroid). A lone archer there must count like a listed one.
    from env.bots.stronghold_bot import _dist2
    for count, x, y in ((1, 62, 63), (5, 62, 63), (1, 90, 61), (5, 90, 61)):
        game, bot = _staging_game()
        game.data["enemy"]["units"] = [{"id": 400 + i, "type": "swordsman", "owner": 2, "x": 200, "y": 200} for i in range(40)]
        game.data["enemy"]["unit_groups"] = [
            {"type": "swordsman", "owner": 2, "count": 36, "x": 200, "y": 200, "unit_ids": list(range(440, 476))},
            {"type": "archer", "owner": 2, "count": count, "x": x, "y": y, "unit_ids": list(range(500, 500 + count))}]
        (point,) = [m[0][2:] for m in _moves_by_turn(_staged(game, bot, [0])).values()]
        reach = bot.SHOT_RANGE + (0 if count == 1 else bot.GROUP_SPREAD)
        assert _dist2(*point, x, y) > reach ** 2, (count, x, y, point)
        if (x, y) == (62, 63):  # a lone archer gets (43, 43), as when listed in enemy.units; a group of 5 is pushed further
            assert (point == (43, 43)) == (count == 1), (count, point)
        else:  # (60, 61) is 30 tiles away: clear of one archer, not of a group that may spread 10 tiles
            assert (point == (60, 61)) == (count == 1), (count, point)


def test_a_refused_staging_move_waits_like_any_other_retry():
    # Finding 3: the game refuses every move of the assassins; the gate stays at 100 until the cap.
    from crusader import CrusaderError
    game, bot = _lord_game()

    def move(ids, x, y):
        game.calls.append(("move", ids, x, y))
        if set(ids) & set(WAVE):
            raise CrusaderError("refused")
        return {"queued": True}
    game.move = move
    log = _steps(game, bot, range(0, 50))
    tries = sorted(t for t, calls in log.items() if any(c[0] == "move" and set(c[1]) & set(WAVE) for c in calls))
    assert tries == list(range(0, bot.GATE_HOLD_CAP, bot.STAGE_RETRY))  # 12 attempts, not 48
    assert min(t for t, calls in log.items() if ("attack", WAVE, 100) in calls) == bot.GATE_HOLD_CAP


@pytest.mark.usefixtures("v4_geometry")
def test_malformed_numbers_never_crash_staging():
    # Finding 4: 1e200 overflows the squared distance, NaN breaks round(); neither may reach the arithmetic.
    def unit(data, uid):
        return next(u for u in data["units"] if u["id"] == uid)
    cases = {
        "tower x 1e200": (lambda d: d["enemy"]["buildings"].append(
            {"id": 95, "type": "round_tower", "owner": 2, "x": 1e200, "y": 63, "health": 100}), (60, 61)),
        "archer x inf": (lambda d: d["units"].append(
            {"id": 300, "type": "archer", "owner": 2, "x": float("inf"), "y": 63}), (60, 61)),
        "archer group y nan": (lambda d: d["enemy"].update(unit_groups=[
            {"type": "archer", "owner": 2, "count": 1, "x": 62, "y": float("nan")}]), (60, 61)),
        "assassin x 1e200": (lambda d: unit(d, 20).update(x=1e200), (60, 61)),
        "gate x nan": (lambda d: d["enemy"]["buildings"][0].update(x=float("nan")), None),
        "gate y inf": (lambda d: d["enemy"]["buildings"][0].update(y=float("inf")), None),
    }
    for name, (spoil, point) in cases.items():
        game, bot = _lord_game()
        spoil(game.data)
        log = _steps(game, bot, range(0, 50))
        held = [m for t, m in _moves_by_turn(log).items() if t < bot.GATE_HOLD_CAP]
        assert all(m[0][2:] == point for m in held) and bool(held) == (point is not None), name
        assert min(t for t, calls in log.items() if ("attack", WAVE, 100) in calls) == bot.GATE_HOLD_CAP, name


# Astra's review of #40 (fb6e9af). Gate 90 at (78, 79), keep (10, 10): the staging point is (60, 61), 25 tiles
# back, so a crewed ram starts staging within 105 tiles of the gate.
def _ram(game):
    return next(u for u in game.data["units"] if u["id"] == 40)


@pytest.mark.usefixtures("v4_geometry")
def test_only_a_ram_with_a_known_positive_crew_counts_as_near():
    # Finding 1: targeted from 106 tiles on turn 0, the ram is 105 tiles away from turn 1 on.
    def run(crew, grouped=False):
        game, bot = _lord_game()

        def each(turn):
            if grouped and turn > 1:
                return  # the groups made on turn 1 stay as they are
            ram = _ram(game)
            ram.update(x=78, y=185 if turn == 0 else 184)
            if turn and crew != "keep":
                ram.pop("crew", None)
                if crew != "missing":
                    ram["crew"] = crew
            if turn and grouped:  # over 100 units: own units only as 8x8-cell groups, which carry no crew
                own = [u for u in game.data["units"] if u.get("owner") == 1]
                game.data["units"] = [u for u in game.data["units"] if u.get("owner") != 1]
                cells = {}
                for u in own:
                    cells.setdefault((u["type"], u["x"] // 8, u["y"] // 8), []).append(u)
                game.data["unit_groups"] = [{"type": k[0], "owner": 1, "count": len(v), "x": v[0]["x"], "y": v[0]["y"],
                                             "unit_ids": [u["id"] for u in v]} for k, v in cells.items()]
        return _moves_by_turn(_steps(game, bot, range(0, 6), each=each, engaged=False))
    staged = run("keep")  # crew 4: the whole wave on the first turn in reach
    assert min(staged) == 1 and staged[1] == [("move", WAVE, 60, 61)]
    for crew in ("missing", None, True, "0", -1, 2.5, 0):
        assert run(crew) == {}, crew
    assert run("keep", grouped=True) == {}


@pytest.mark.usefixtures("v4_geometry")
def test_staging_starts_only_from_this_turns_record_of_the_targeted_gate():
    # Finding 2: the ram targets gate 90 from 200 tiles on turn 0; on turn 1 it is beside the gate (or still far
    # while the gate seems to drop), but this turn's record is gone, moved or not that gatehouse.
    def gate(d):
        return d["enemy"]["buildings"][0]
    spoils = {
        "gate moved": (1, lambda d: gate(d).update(x=350, y=350)),
        "buildings gone": (1, lambda d: d["enemy"].pop("buildings")),
        "gate x gone": (1, lambda d: gate(d).pop("x")),
        "gate x off the map": (1, lambda d: gate(d).update(x=400)),
        "a granary with the gate's id drops": (200, lambda d: d["enemy"].update(buildings=[
            {"id": 90, "type": "granary", "x": 78, "y": 79, "health": 90}])),
        "a bare record with the gate's id drops": (200, lambda d: d["enemy"].update(buildings=[{"id": 90, "health": 90}])),
    }
    for name, (distance, spoil) in spoils.items():
        game, bot = _lord_game()

        def each(turn):
            _ram_at(game, 200 if turn == 0 else distance)
            if turn == 1:
                spoil(game.data)
        log = _steps(game, bot, range(0, 6), each=each, engaged=False)
        assert bot.gate_watch["id"] == 90 and not _moves_by_turn(log), name
    # Control: the real gate dropping 100 -> 90 with the ram still far starts staging on that turn.
    game, bot = _lord_game()
    log = _steps(game, bot, range(0, 6), each=lambda t: (_ram_at(game, 200), gate(game.data).update(
        health=100 if t < 3 else 90)), engaged=False)
    assert min(_moves_by_turn(log)) == 3


@pytest.mark.usefixtures("v4_geometry")
def test_returning_to_a_former_target_needs_the_ram_near_again():
    # Finding 3: gate 91 at (350, 79). The ram stages for 90 at 104 tiles (turn 0), switches to 91 at turn 4 and
    # back to 90 at turn 5, 131 tiles out: no move for either switch.
    game, bot = _lord_game()
    game.data["enemy"]["buildings"].append({"id": 91, "type": "gatehouse", "x": 350, "y": 79, "health": 100})
    xs = [182, 191, 200, 209, 218, 209]
    log = _steps(game, bot, range(0, 6), each=lambda t: _ram(game).update(x=xs[t], y=79), engaged=False)
    targets = [next(c[2] for c in calls if c[0] == "attack_building") for calls in log.values()]
    assert targets == [90, 90, 90, 90, 91, 90]
    assert _moves_by_turn(log) == {0: [("move", WAVE, 60, 61)]}


@pytest.mark.usefixtures("v4_geometry")
def test_a_later_start_never_sends_more_staging_moves_than_pr39():
    # Finding 4: the ram walks in to 105 tiles by turn 2; an archer at (62, 63) shows on turn 0 and from 3 on.
    # #39 ordered (43, 43) on turn 0 and kept that distance while the archer was hidden: 12 moves to release.
    Old = _siege_bot_at("5c40207")
    from env.bots.siege_bot import SiegeBot
    archer = {"id": 300, "type": "archer", "owner": 2, "x": 62, "y": 63}
    ys = [211, 195]
    moves = []
    for cls in (Old, SiegeBot):
        game, _ = _lord_game()
        bot = cls(player=1)
        bot.starting_units_assigned = True

        def each(turn):
            _ram(game).update(x=78, y=ys[turn] if turn < 2 else 184)
            game.data["units"] = [u for u in game.data["units"] if u["id"] != 300] + ([] if turn in (1, 2) else [archer])
        log = _steps(game, bot, range(0, 50), each=each, engaged=False)
        moves.append({t: m for t, m in _moves_by_turn(log).items() if t < bot.GATE_HOLD_CAP})
    old, new = moves
    assert len(old) == 12 and len(new) <= len(old)
    # Turn 2 (105 tiles) is the first in reach of the fixed trigger. Then 4 turns apart, as #39.
    assert min(new) == 2 and _spaced(new)
    assert {m[0][2:] for m in new.values()} == {(43, 43)}


@pytest.mark.usefixtures("v4_geometry")
def test_a_start_seen_with_no_orders_left_is_kept_for_the_next_turn():
    # Finding 5: in reach (105 tiles) on turn 0 with 3 order slots, all spent before staging; 106 tiles from turn 1.
    game, bot = _lord_game()

    def each(turn):
        game.data["orders_remaining"] = 3 if turn == 0 else 12
        _ram_at(game, 105 if turn == 0 else 106)
    log = _steps(game, bot, range(0, 10), each=each, engaged=False)
    assert len(log[0]) == 3 and not _wave_moves(log[0])
    assert min(_moves_by_turn(log)) == 1 and _moves_by_turn(log)[1] == [("move", WAVE, 60, 61)]


# Astra's delta re-review 1 of #40 (44b3808).
def _pair(each, turns=range(0, 50), wave_move=None):
    """Full steps of #39 (5c40207) and this bot on _lord_game, each(game, turn) editing the game first.
    Returns ({turn: wave moves} before release, ...) for both, and the release turns."""
    Old = _siege_bot_at("5c40207")
    from env.bots.siege_bot import SiegeBot
    out = []
    for cls in (Old, SiegeBot):
        game, _ = _lord_game()
        if wave_move:
            wave_move(game)
        bot = cls(player=1)
        bot.starting_units_assigned = True
        log = _steps(game, bot, turns, each=lambda t: each(game, t), engaged=False)
        release = min(t for t, calls in log.items() if ("attack", WAVE, 100) in calls)
        out.append(({t: m for t, m in _moves_by_turn(log).items() if t < release}, release))
    return out


@pytest.mark.usefixtures("v4_geometry")
def test_a_retarget_on_the_last_order_slot_adds_no_staging_move():
    # Finding 1: gate 91 at (278, 79); the ram at x 177 is nearer 90, at 179 nearer 91. Turn 1 has 2 slots,
    # spent on the trade and the accepted attack on 91; on turn 2 the ram is back on 90. #39 sends 12 moves.
    def once(game, t):
        if t == 0:
            game.data["enemy"]["buildings"].append({"id": 91, "type": "gatehouse", "x": 278, "y": 79, "health": 100})
        game.data["orders_remaining"] = 2 if t == 1 else 12
        _ram(game).update(x=179 if t == 1 else 177, y=79)

    def alternating(game, t):
        once(game, 0) if t == 0 else None
        game.data["orders_remaining"] = 2 if t % 2 else 12
        _ram(game).update(x=179 if t % 2 else 177, y=79)
    for name, each in (("once", once), ("alternating", alternating)):
        (old, old_release), (new, new_release) = _pair(each)
        assert len(old) == 12 and old_release == new_release, name
        assert len(new) <= len(old) and _spaced(new), (name, sorted(new))


@pytest.mark.usefixtures("v4_geometry")
def test_a_refused_or_ignored_staging_move_waits_four_turns():
    # Finding 2: the ram walks in from 200 tiles at 5 a turn (in reach from turn 19); the wave never moves, and
    # every move of it is refused, or accepted without effect. #39's clock had its last attempt at 16.
    from crusader import CrusaderError

    def refuse(game):
        def move(ids, x, y):
            game.calls.append(("move", ids, x, y))
            if set(ids) & set(WAVE):
                raise CrusaderError("refused")
            return {"queued": True}
        game.move = move
    for wave_move in (refuse, None):
        (old, _), (new, release) = _pair(lambda game, t: _ram_at(game, max(6, 200 - 5 * t)), wave_move=wave_move)
        assert min(new) == 19 and sorted(new) == list(range(19, release, 4)), sorted(new)
        assert len(new) <= len(old)
    # A changed point is still ordered at once: a threat appearing pushes the wave back the next turn.
    game, bot = _lord_game()

    def threat(t):
        _ram_at(game, 100)
        if t == 1:
            game.data["units"].append({"id": 300, "type": "archer", "owner": 2, "x": 62, "y": 63})
    moves = _moves_by_turn(_steps(game, bot, range(0, 3), each=threat, engaged=False))
    assert moves == {0: [("move", WAVE, 60, 61)], 1: [("move", WAVE, 43, 43)]}


@pytest.mark.usefixtures("v4_geometry")
def test_a_wave_that_appears_on_the_first_drop_stages_on_it():
    # Finding 4: the ram parked 200 tiles out; no assassins on turn 0 (gate targeted at 100); they are back on
    # turn 1 with the gate at 90 from then on.
    game, bot = _lord_game()
    wave = [u for u in game.data["units"] if u["id"] in WAVE]

    def each(t):
        _ram_at(game, 200)
        game.data["units"] = [u for u in game.data["units"] if u["id"] not in WAVE] + (wave if t else [])
        game.data["enemy"]["buildings"][0]["health"] = 100 if t == 0 else 90
    moves = _moves_by_turn(_steps(game, bot, range(0, 6), each=each, engaged=False))
    assert min(moves) == 1 and moves[1] == [("move", WAVE, 60, 61)]


@pytest.mark.usefixtures("v4_geometry")
def test_a_boolean_gate_coordinate_is_no_current_record():
    # Finding 5: gate 90 at (1, 79), targeted at 100 from 200 tiles; on turn 1 its x is True (== 1) at health 90.
    game, bot = _lord_game()
    gate = game.data["enemy"]["buildings"][0]
    gate.update(x=1)

    def each(t):
        next(u for u in game.data["units"] if u["id"] == 40).update(x=1, y=279)
        if t == 1:
            gate.update(x=True, health=90)
    assert not _moves_by_turn(_steps(game, bot, range(0, 6), each=each, engaged=False))


# v5 (after the q17f live run): the real 26 assassins, and a 30-tile shot range with v4's 110-tile start.
def test_the_shipped_staging_geometry():
    """Stationary wave units took Arabian archer hits from up to 29.8 tiles (q17e/q17f): the point now keeps more
    than 30 tiles from the gate and every threat in view. The start stays where v4 had it on Saladin: a crewed ram
    within 110 tiles of the gate (30-tile point + 80)."""
    from env.bots.stronghold_bot import _dist2
    for threat in (None, {"id": 300, "type": "archer", "owner": 2, "x": 62, "y": 63}):
        game, bot = _lord_game()
        if threat:
            game.data["units"].append(threat)
        log = _steps(game, bot, range(0, 4), each=lambda t: _ram_at(game, 111 if t < 2 else 110), engaged=False)
        moves = _moves_by_turn(log)
        assert min(moves) == 2, threat  # 111 tiles: not yet; 110: the whole wave goes
        (point,) = {m[0][2:] for m in moves.values()}
        assert _dist2(*point, 78, 79) > 30 ** 2 and _dist2(*point, 10, 10) < _dist2(78, 79, 10, 10), (threat, point)
        if threat:
            assert _dist2(*point, 62, 63) > 30 ** 2, point
        else:  # the first 5-tile step past 30: 35 tiles back on the gate-keep line, not #39/#40's (60, 61)
            assert point == (53, 54)


def _spearmen_game(gold=426, idle=18):
    """q17f slice 33: the wave pool holds the assassins plus 7 starting spearmen; ram and catapult stand."""
    game, bot = _lord_game()
    game.data["units"] += [{"id": i, "owner": 1, "type": "spearman", "x": 15, "y": 15} for i in range(60, 67)]
    game.data["units"] += [{"id": i, "owner": 1, "type": "assassin", "x": 15, "y": 15} for i in range(30, 39)]
    game.data.update(gold=gold, idle_peasants=idle)
    return game, bot


def test_with_a_gate_targeted_only_assassins_fill_the_armed_wave():
    # 19 assassins + 7 spearmen = 26 in the pool. With the gate targeted the bot buys the 7 missing assassins from
    # gold above 370 (the reserve plus one ram crew): 790 buys all 7, 426 (q17f) none. Without a targeted gate the
    # pool count stays the #33 rule and buys none.
    for targeted, gold, bought in ((True, 790, 7), (True, 426, 0), (True, 789, 6), (False, 790, 0)):
        game, bot = _spearmen_game(gold=gold)
        bot.pools["assault_wave"] = set(range(20, 39)) | set(range(60, 67))
        bot.pools["home_guard"] = set(range(10, 16))
        bot.pools["engineers"] = set(range(1, 7))
        if targeted:
            bot.gate_watch = {"id": 90, "x": 78, "y": 79, "health": 100, "drop": None, "readings": 0, "seen": None}
        bot.turn = 33
        bot._orders_left = 12
        bot._recruit_step(game, game.data)
        assert not game.calls  # nothing before the other orders
        bot._buy_extra_assassins(game)
        recruits = [c for c in game.calls if c[0] == "recruit"]
        assert recruits == ([("recruit", "assassin", bought)] if bought else []), (targeted, gold)
        assert game.data["gold"] == gold - 60 * bought


def test_only_recruits_and_staging_differ_from_v4_over_a_whole_siege():
    """Full steps against v4 (10a85ed) with 7 spearmen in the wave and gold and idle peasants topped up every turn
    (the fake never spawns recruits): every call except assassin recruits and the held wave's moves is the same,
    the release turn too, and this bot buys at least as many assassins every turn."""
    Old = _siege_bot_at("10a85ed")
    from env.bots.siege_bot import SiegeBot
    falls = {36: 90, 37: 80, 38: 60, 39: 40, 40: 30, 41: 20}
    runs, bought = [], []
    for cls in (Old, SiegeBot):
        game, _ = _spearmen_game(gold=700, idle=20)
        bot = cls(player=1)
        bot.starting_units_assigned = True
        log, buys = [], []
        for turn in range(70):
            game.data.update(gold=700, idle_peasants=20)
            if turn >= 42:
                game.data["enemy"]["buildings"] = []
                game.data["view"] = {"rows": [[79, 70, 85]]}
            else:
                game.data["enemy"]["buildings"][0]["health"] = falls.get(turn, 100)
            _ram_at(game, max(6, 200 - 5 * turn))
            bot.turn = turn
            game.calls.clear()
            bot.step(game)
            bot.resolved({"results": [{"ok": True} for _ in bot.pending]})
            staging = [] if bot.breached else [c for c in game.calls if c[0] == "move" and c[1] != [41]]
            buys.append(sum(c[2] for c in game.calls if c[:2] == ("recruit", "assassin")))
            log.append(([c for c in game.calls if c not in staging and c[:2] != ("recruit", "assassin")], bot.breached))
        runs.append((log, bot.gate_watch, bot.crew_bought, bot.pools))
        bought.append(buys)
    assert runs[0] == runs[1]
    assert [b for _, b in runs[1][0]].index(True) == 42
    assert all(new >= old for old, new in zip(*bought)) and sum(bought[1]) > sum(bought[0])


# Astra's delta re-review 3 of #40 (23e6e7d).
def _against_v4(each, gold=900, idle=20, turns=range(0, 50), carry=False):
    """Full steps of v4 (10a85ed) and this bot on _spearmen_game; each(game, turn) edits the game first, and gold
    and idle peasants are reset every turn unless carry. Returns, per bot, ([(calls other than assassin recruits
    and staging moves, breached)] per turn, [assassins bought per turn])."""
    Old = _siege_bot_at("10a85ed")
    from env.bots.siege_bot import SiegeBot
    out = []
    for cls in (Old, SiegeBot):
        game, _ = _spearmen_game(gold=gold, idle=idle)
        bot = cls(player=1)
        bot.starting_units_assigned = True
        log, buys = [], []
        for turn in turns:
            if not carry:
                game.data.update(gold=gold, idle_peasants=idle)
            each(game, turn)
            bot.turn = turn
            game.calls.clear()
            bot.step(game)
            bot.resolved({"results": [{"ok": True} for _ in bot.pending]})
            staging = [] if bot.breached else [c for c in game.calls if c[0] == "move" and c[1] != [41]]
            buys.append(sum(c[2] for c in game.calls if c[:2] == ("recruit", "assassin")))
            log.append(([c for c in game.calls if c not in staging and c[:2] != ("recruit", "assassin")], bot.breached))
        out.append((log, buys))
    return out


def test_extra_assassins_never_take_a_siege_orders_slot():
    # Finding 1: turn 1 has 2 slots (the trade and the ram's attack) or 3 (and the catapult's move). With two gates
    # the ram retargets gate 91 on that turn, so a lost attack would let gate 90's fall release the wave on 2.
    def two_gates(game, t):
        if t == 0:
            game.data["enemy"]["buildings"].append({"id": 91, "type": "gatehouse", "x": 278, "y": 79, "health": 100})
        game.data["orders_remaining"] = 2 if t == 1 else 12
        game.data["enemy"]["buildings"][0]["health"] = 0 if t >= 2 else 100
        _ram(game).update(x=177 if t == 0 else 179, y=79)

    def one_gate(slots):
        def each(game, t):
            game.data["orders_remaining"] = slots if t == 1 else 12
            _ram(game).update(x=78, y=179)
        return each
    for name, each in (("two gates", two_gates), ("2 slots", one_gate(2)), ("3 slots", one_gate(3))):
        (old, _), (new, buys) = _against_v4(each)
        assert old == new, name
        assert [b for _, b in new].index(True) == 48, name
        assert buys[1] == 0 and sum(buys) > 0, (name, buys)  # bought on later turns, with slots to spare


def test_extra_assassins_leave_gold_for_a_ram_re_crew():
    # Finding 2: no free engineers, the ram (crew 4) 100 tiles out loses its crew on turn 2; gold is carried over.
    # v4 buys the 4 engineers from 426 and keeps 306; the extra assassins must not have spent that gold.
    def each(game, t):
        if t == 0:
            game.data["units"] = [u for u in game.data["units"] if u["type"] != "engineer"]
        _ram(game).update(x=78, y=179, crew=0 if t >= 2 else 4)
    for gold in (426, 900):
        (old, _), (new, buys) = _against_v4(each, gold=gold, turns=range(0, 6), carry=True)
        assert old == new, gold
        assert ("recruit", "engineer", 4) in new[2][0], gold
        assert sum(buys) == (0 if gold == 426 else 7), (gold, buys)


def test_production_geometry_never_stages_more_than_pr39():
    # Finding 3, at the shipped 30-tile reach and 110-tile trigger (no fixture). The ram is 100 tiles out from
    # turn 0. (a) An archer at (30, 73) from turn 1, the wave never moving: #39 re-orders it 12 times.
    # (b) No archer, the wave standing on #39's point (60, 61) from turn 1: #39 orders it once.
    def archer(game, t):
        _ram(game).update(x=78, y=179)
        if t == 1:
            game.data["units"].append({"id": 300, "type": "archer", "owner": 2, "x": 30, "y": 73})

    def parked(game, t):
        _ram(game).update(x=78, y=179)
        if t >= 1:
            for u in game.data["units"]:
                if u["id"] in WAVE:
                    u.update(x=60, y=61)
    for name, each, count in (("archer", archer, 12), ("parked", parked, 1)):
        (old, old_release), (new, new_release) = _pair(each)
        assert len(old) == count and old_release == new_release, name
        assert len(new) <= len(old) and _spaced(new), (name, sorted(new))


def test_a_malformed_engine_id_is_ignored_by_the_wave_count():
    # Finding 4: an own portable shield with a list id on turn 1, when the gate shows health 0: released, no crash.
    game, bot = _lord_game()

    def each(turn):
        if turn == 1:
            game.data["enemy"]["buildings"][0]["health"] = 0
            game.data["units"].append({"type": "portable_shield", "owner": 1, "id": [], "x": 10, "y": 12})
    log = _steps(game, bot, range(0, 2), each=each, engaged=False)
    assert ("attack", WAVE, 100) in log[1]
