"""Self-check for score.py on synthetic signed logs. Usage: python3 verifier/test_score.py"""
import hashlib
import hmac
import json
import os
import sys
import tempfile

sys.path.insert(0, os.path.dirname(__file__))
from score import score  # noqa: E402

KEY = b"test-key"
PINS = {"exe_sha256": "e" * 64, "ucp3_version": "3.0.7", "module_sha256": "m" * 64, "save_sha256": "s" * 64}
EXPECTED = {"scenario_sha256": "abc", "baseline": 10.0, "oracle": 20.0, "metric": "mean_food_13_36",
            "params": {"first": 13, "last": 36}, "months": 36, "ticks_per_month": 800, "pins": PINS, "reward": "raw"}


def write_log(entries):
    path = tempfile.mktemp(suffix=".jsonl")
    prev = ""
    with open(path, "w") as f:
        for seq, e in enumerate(entries):
            e = {"seq": seq, "prev": prev, **e}
            e["mac"] = prev = hmac.new(KEY, json.dumps(e, sort_keys=True).encode(), hashlib.sha256).hexdigest()
            f.write(json.dumps(e, sort_keys=True) + "\n")
    return path


def run(food=lambda k: 15.0, months=36, end=True, end_tick=28800, start=None):
    entries = [{"kind": "start", "scenario_sha256": "abc", "tick_budget": 28800, **PINS, **(start or {})}]
    entries += [{"kind": "event", "type": "month_end", "month": k, "tick": 800 * k, "food_produced": food(k)}
                for k in range(1, months + 1)]
    if end:
        entries.append({"kind": "end", "tick": end_tick, "months": months})
    return write_log(entries)


def rejects(path, why, expected=EXPECTED):
    try:
        score(expected, path, KEY)
    except ValueError as e:
        assert why in str(e), e
        return
    raise AssertionError(f"accepted a run that should fail: {why}")


def test_metric_is_mean_of_months_13_to_36():
    r = score(EXPECTED, run(food=lambda k: 1000.0 if k <= 12 else float(k)), KEY)
    assert r["raw"] == sum(range(13, 37)) / 24, r  # months 1-12 do not count
    assert r["complete"] == 1 and r["months"] == 36


def test_reward_is_the_raw_metric_in_game_units():
    # no nop subtraction, no oracle in the formula (Scoring decision): reward == raw food a month
    for food in (5.0, 15.0, 20.0, 25.0):
        r = score(EXPECTED, run(food=lambda k: food), KEY)
        assert r["reward"] == r["raw"] == food and r["delta_vs_nop"] == food - EXPECTED["baseline"], r


def test_dev_tasks_keep_the_normalized_reward():
    dev = {k: v for k, v in EXPECTED.items() if k != "reward"}
    assert score(dev, run(food=lambda k: 15.0), KEY)["reward"] == 0.5
    assert score(dev, run(food=lambda k: 25.0), KEY)["reward"] == 1.5


def test_details_hold_the_diagnostics():
    r = score({**EXPECTED, "bound": 40.0}, run(food=lambda k: 15.0), KEY)
    assert r["fraction_of_bound"] == 0.375 and r["complete"] == 1 and r["gate"] == 1, r


def test_incomplete_runs_rejected():
    rejects(run(end=False), "no end entry")
    rejects(run(end_tick=12000), "ended at tick 12000")
    rejects(run(months=35, end_tick=28800), "with 35 months")


def test_pinned_hashes_checked():
    for k in PINS:
        rejects(run(start={k: "tampered"}), k)


def test_seed_checked():
    seeded = {**EXPECTED, "seed": 1}
    score(seeded, run(start={"seed": 1}), KEY)
    rejects(run(start={"seed": 999}), "seed", seeded)


CRISIS = {**EXPECTED, "metric": "crisis_months_stable", "params": {"hold": 3, "months": 18}, "months": 18,
          "baseline": 0.0, "oracle": 12.0}


def crisis_run(month, events=(), rations=lambda k: "normal"):
    """18 months; month(k) gives (popularity, food_stock, food_eaten)."""
    entries = [{"kind": "start", "scenario_sha256": "abc", "tick_budget": 14400, **PINS}]
    for k in range(1, 19):
        pop, stock, ate = month(k)
        entries.append({"kind": "event", "type": "month_end", "month": k, "tick": 800 * k, "popularity": pop,
                        "food_stock": stock, "food_eaten": ate, "rations": rations(k)})
    entries += [{"kind": "event", "type": t, "tick": 800 * 5} for t in events]
    entries.append({"kind": "end", "tick": 14400, "months": 18})
    return write_log(entries)


def test_crisis_stable_after_three_months_in_a_row():
    # stable from month 4; month 6 is a broken streak (popularity 49), so months 7-9 make it: 18 - 9 = 9
    r = score(CRISIS, crisis_run(lambda k: (49 if k < 4 or k == 6 else 60, 10, 5)), KEY)
    assert r["raw"] == 9.0 and r["reward"] == 9.0, r


def test_crisis_food_coverage_uses_real_eaten():
    # popularity is fine throughout, but stock < eaten until month 5, and the stores are empty in month 6
    r = score(CRISIS, crisis_run(lambda k: (80, 0 if k == 6 else 10 if k >= 5 else 4, 0 if k == 6 else 5)), KEY)
    assert r["raw"] == 18 - 9, r  # months 7, 8, 9
    # a tiny town that ate nothing in a month is still stable if food is in store
    assert score(CRISIS, crisis_run(lambda k: (80, 3, 0)), KEY)["raw"] == 15


def test_crisis_recovery_must_last_and_feed_the_town():
    # Astra's loophole: stable months 1-3 on one unit of food, then 15 starving months: no longer the full 15
    starve = score(CRISIS, crisis_run(lambda k: (60, 1, 0) if k <= 3 else (60, 0, 0)), KEY)
    assert starve["reward"] == 0.0 and starve["gate"] == 0, starve
    assert score(CRISIS, crisis_run(lambda k: (60, 1, 0) if k <= 3 else (40, 5, 1)), KEY)["reward"] == 0.0
    # rations "none" never counts as stable: months 1-6 unfed, stable from 7: 18 - 9
    r = score(CRISIS, crisis_run(lambda k: (60, 10, 0), rations=lambda k: "none" if k <= 6 else "normal"), KEY)
    assert r["raw"] == 9.0 and r["gate"] == 1, r


def test_crisis_must_stay_fed_after_the_streak():
    # stable months 1-3, then rations "none" with food still in store: not recovered (Astra 2026-11-05)
    r = score(CRISIS, crisis_run(lambda k: (60, 10, 0), rations=lambda k: "normal" if k <= 3 else "none"), KEY)
    assert r["reward"] == 0.0 and r["gate"] == 0, r
    # stores that stop covering what the town eats after the streak fail too
    r = score(CRISIS, crisis_run(lambda k: (60, 10, 5) if k <= 3 else (60, 2, 5)), KEY)
    assert r["reward"] == 0.0 and r["gate"] == 0, r


def test_crisis_never_stable_scores_zero():
    r = score(CRISIS, crisis_run(lambda k: (45, 50, 5)), KEY)
    assert r["raw"] == 0.0 and r["reward"] == 0.0, r


def test_crisis_abandoned_town_scores_zero():
    r = score(CRISIS, crisis_run(lambda k: (90, 50, 5), events=("game_over",)), KEY)
    assert r["gate"] == 0 and r["reward"] == 0.0, r


TAX = {**EXPECTED, "metric": "net_tax_floor", "params": {"first": 13, "last": 24, "floor": 50}, "months": 24,
       "baseline": 0.0, "oracle": 40.0}


def tax_run(month, months=24, events=()):
    """month(k) gives (tax_receipts, bribes_paid, popularity)."""
    entries = [{"kind": "start", "scenario_sha256": "abc", "tick_budget": 800 * months, **PINS}]
    for k in range(1, months + 1):
        tax, bribes, pop = month(k)
        entries.append({"kind": "event", "type": "month_end", "month": k, "tick": 800 * k, "tax_receipts": tax,
                        "bribes_paid": bribes, "popularity": pop})
    entries += [{"kind": "event", "type": t, "tick": 800 * 5} for t in events]
    entries.append({"kind": "end", "tick": 800 * months, "months": months})
    return write_log(entries)


def test_net_tax_is_receipts_minus_bribes():
    # a bribe paid in a window month counts against that month's tax
    r = score(TAX, tax_run(lambda k: (50.0, 30.0 if k % 2 else 0.0, 60)), KEY)
    assert r["raw"] == 35.0 and r["reward"] == 35.0, r


def test_net_tax_floor_breach_scores_zero():
    r = score(TAX, tax_run(lambda k: (80.0, 0.0, 49.9 if k == 20 else 70)), KEY)
    assert r["raw"] == 0.0 and r["reward"] == 0.0, r


def test_net_tax_months_outside_window_ignored():
    # huge tax and a popularity collapse in months 1-12 change nothing
    r = score(TAX, tax_run(lambda k: (999.0, 0.0, 10) if k <= 12 else (40.0, 0.0, 50)), KEY)
    assert r["raw"] == 40.0 and r["reward"] == 40.0, r


def test_net_tax_missing_window_months_rejected():
    rejects(tax_run(lambda k: (40.0, 0.0, 60), months=23), "with 23 months")
    from score import net_tax_floor
    try:
        net_tax_floor([{"month": k, "tax_receipts": 1, "bribes_paid": 0, "popularity": 60} for k in range(1, 20)], {}, {},
                      TAX["params"])
    except ValueError as e:
        assert "not all in the log" in str(e)
    else:
        raise AssertionError("a window with missing months was scored")


def test_net_tax_abandoned_town_scores_zero():
    r = score(TAX, tax_run(lambda k: (40.0, 0.0, 60), events=("game_over",)), KEY)
    assert r["gate"] == 0 and r["reward"] == 0.0, r


def test_forged_entry_rejected():
    path = run()
    lines = open(path).read().splitlines()
    e = json.loads(lines[20])
    e["food_produced"] = 999.0
    lines[20] = json.dumps(e, sort_keys=True)
    open(path, "w").write("\n".join(lines) + "\n")
    rejects(path, "chain broken")


SIEGE = {**EXPECTED, "metric": "siege_defense", "params": {}, "months": 12, "baseline": 0.0, "oracle": 6.0}


def siege_run(events):
    """events: (type, tick) pairs logged among 12 complete months."""
    entries = [{"kind": "start", "scenario_sha256": "abc", "tick_budget": 9600, **PINS}]
    entries += [{"kind": "event", "type": "month_end", "month": k, "tick": 800 * k} for k in range(1, 13)]
    entries += [{"kind": "event", "type": kind, "tick": tick} for kind, tick in events]
    entries.append({"kind": "end", "tick": 9600, "months": 12})
    return write_log(entries)


def test_siege_months_left_after_the_last_attacker():
    r = score(SIEGE, siege_run([("siege_arrived", 1700), ("siege_defeated", 4800)]), KEY)
    assert r["raw"] == 6.0 and r["reward"] == 6.0 and r["gate"] == 1, r
    r = score(SIEGE, siege_run([("siege_arrived", 1700), ("siege_defeated", 7200)]), KEY)
    assert r["raw"] == 3.0 and r["reward"] == 3.0, r


def test_siege_lord_died_scores_zero():
    # even after winning: the lord died first (Castle Builder respawns a lord; the run's lord is still dead)
    r = score(SIEGE, siege_run([("siege_arrived", 1700), ("lord_died", 4000), ("siege_defeated", 4800)]), KEY)
    assert r["reward"] == 0.0 and r["gate"] == 0, r


def test_siege_attackers_left_at_horizon_scores_zero():
    r = score(SIEGE, siege_run([("siege_arrived", 1700)]), KEY)
    assert r["reward"] == 0.0 and r["gate"] == 0, r
    r = score(SIEGE, siege_run([]), KEY)  # the attack never came
    assert r["reward"] == 0.0 and r["gate"] == 0, r


def test_siege_events_after_the_budget_ignored():
    r = score(SIEGE, siege_run([("siege_arrived", 1700), ("siege_defeated", 9650)]), KEY)
    assert r["reward"] == 0.0 and r["gate"] == 0, r


def test_siege_incomplete_run_rejected():
    entries = [{"kind": "start", "scenario_sha256": "abc", "tick_budget": 9600, **PINS}]
    entries += [{"kind": "event", "type": "month_end", "month": k, "tick": 800 * k} for k in range(1, 6)]
    entries += [{"kind": "event", "type": "siege_arrived", "tick": 1700}, {"kind": "event", "type": "siege_defeated", "tick": 3200}]
    rejects(write_log(entries), "no end entry", SIEGE)


SKIRMISH = {**EXPECTED, "metric": "skirmish_win", "params": {}, "months": 18, "baseline": 0.0, "oracle": 9.0}


def skirmish_run(events, months=18, end=True, end_tick=14400, game_over=None):
    """events: (type, tick) pairs logged among complete months of an 18-month (14400-tick) skirmish."""
    entries = [{"kind": "start", "scenario_sha256": "abc", "tick_budget": 14400, **PINS}]
    entries += [{"kind": "event", "type": "month_end", "month": k, "tick": 800 * k} for k in range(1, months + 1)]
    entries += [{"kind": "event", "type": kind, "tick": tick, **({"player": 2} if kind == "enemy_lord_died" else {})}
                for kind, tick in events]
    if end:
        entries.append({"kind": "end", "tick": end_tick, "months": months, "game_over": game_over})
    return write_log(entries)


def test_skirmish_match_the_game_ended_is_complete():
    # the win ends the match: the bridge stops the clock at the match_end tick (on its 50-tick grid)
    won = [("enemy_lord_died", 4550), ("match_end", 4550)]
    r = score(SKIRMISH, skirmish_run(won, months=5, end_tick=4550, game_over="match won"), KEY)
    assert r["raw"] == 12.3125 and r["gate"] == 1 and r["complete"] == 1, r
    # an early end without the game's match_end, or with the wrong month count, is incomplete
    rejects(skirmish_run([("enemy_lord_died", 4550)], months=5, end_tick=4550, game_over="match won"), "incomplete run", SKIRMISH)
    rejects(skirmish_run(won, months=4, end_tick=4550, game_over="match won"), "incomplete run", SKIRMISH)
    rejects(skirmish_run(won, months=5, end_tick=4600, game_over="match won"), "incomplete run", SKIRMISH)
    # lost: the CPU lord killed ours
    lost = [("lord_died", 6000), ("match_end", 6000)]
    r = score(SKIRMISH, skirmish_run(lost, months=7, end_tick=6000, game_over="match lost"), KEY)
    assert r["reward"] == 0.0 and r["gate"] == 0 and r["complete"] == 1, r


def test_skirmish_months_left_after_the_enemy_lord_dies():
    r = score(SKIRMISH, skirmish_run([("enemy_lord_died", 7200)]), KEY)
    assert r["raw"] == 9.0 and r["reward"] == 9.0 and r["gate"] == 1, r
    r = score(SKIRMISH, skirmish_run([("enemy_lord_died", 10800)]), KEY)
    assert r["raw"] == 4.5 and r["reward"] == 4.5, r


def test_skirmish_own_lord_died_scores_zero():
    for events in ([("lord_died", 3000), ("enemy_lord_died", 7200)], [("enemy_lord_died", 7200), ("lord_died", 9000)]):
        r = score(SKIRMISH, skirmish_run(events), KEY)
        assert r["reward"] == 0.0 and r["gate"] == 0, r


def test_skirmish_enemy_lord_alive_at_horizon_scores_zero():
    r = score(SKIRMISH, skirmish_run([]), KEY)
    assert r["reward"] == 0.0 and r["raw"] == 0.0 and r["gate"] == 0, r


def test_skirmish_win_after_the_budget_ignored():
    r = score(SKIRMISH, skirmish_run([("enemy_lord_died", 14450)]), KEY)
    assert r["reward"] == 0.0 and r["gate"] == 0, r


def test_skirmish_incomplete_run_rejected():
    rejects(skirmish_run([("enemy_lord_died", 3200)], months=5, end=False), "no end entry", SKIRMISH)
    rejects(skirmish_run([("enemy_lord_died", 3200)], months=5), "incomplete run", SKIRMISH)



SKS = {**EXPECTED, "metric": "skirmish_score", "params": {}, "months": 18, "baseline": 0.0, "oracle": 342.0}


def sc(earned=500, sold=0, bpts=0, kills=233, lords=1, months=6):
    return {"gold_earned": earned, "market_sales": sold, "building_points": bpts, "kill_points": kills,
            "lord_kills": lords, "months": months}


def sks_run(events, months=18, end_tick=14400, game_over=None, score_at=None, budget=14400):
    """events: (type, tick, extra) triples; every month_end carries game_score inputs (score_at(month) or a default)."""
    entries = [{"kind": "start", "scenario_sha256": "abc", "tick_budget": budget, **PINS}]
    entries += [{"kind": "event", "type": "month_end", "month": k, "tick": 800 * k,
                 "game_score": (score_at or (lambda k: sc(earned=0, kills=10 * k, lords=0, months=k)))(k)}
                for k in range(1, months + 1)]
    entries += [{"kind": "event", "type": kind, "tick": tick, **extra} for kind, tick, extra in events]
    entries.append({"kind": "end", "tick": end_tick, "months": months, "game_over": game_over})
    return write_log(entries)


def test_skirmish_score_is_the_games_formula():
    # the oracle's live match (the game itself stored 342 at 0x00DF5A44): (500/10 + 233) * 1.25 * 200 / 206
    won = [("enemy_lord_died", 4750, {"player": 2}), ("match_end", 4800, {"result": "won", "game_score": sc()})]
    r = score(SKS, sks_run(won, months=6, end_tick=4800, game_over="match won"), KEY)
    assert r["raw"] == 342.0 and r["reward"] == 342.0 and r["gate"] == 1 and r["complete"] == 1, r


def test_skirmish_score_takes_market_sales_out():
    # 2000 gold of sales would add 200 points before the lord-kill bonus; the bench removes them
    won = [("match_end", 4800, {"result": "won", "game_score": sc(earned=2500, sold=2000)})]
    r = score(SKS, sks_run(won, months=6, end_tick=4800, game_over="match won"), KEY)
    assert r["raw"] == 342.0, r


def test_skirmish_score_at_the_horizon_without_a_match_end():
    r = score(SKS, sks_run([]), KEY)  # month 18: (0 + 180) * 200 / 218
    assert r["raw"] == 165.0 and r["gate"] == 1, r


def test_skirmish_score_zero_if_your_lord_died():
    r = score(SKS, sks_run([("lord_died", 6000, {}), ("match_end", 6000, {"result": "lost", "game_score": sc(lords=0)})],
                           months=7, end_tick=6000, game_over="match lost"), KEY)
    assert r["reward"] == 0.0 and r["gate"] == 0 and r["complete"] == 1, r


MISSION = {**SKS, "metric": "mission_outcome", "months": 18}


def test_mission_won_when_the_game_ends_it_as_won():
    r = score(MISSION, sks_run([("match_end", 542, {"result": "won", "game_score": sc()})], months=0, end_tick=542,
                               game_over="match won"), KEY)
    assert r["reward"] == 1.0 and r["outcome"] == "won" and r["end_month"] == 1 and r["end_tick"] == 542, r


def test_mission_lost_or_unfinished_scores_zero():
    lost = score(MISSION, sks_run([("match_end", 4000, {"result": "lost", "game_score": sc()})], months=5, end_tick=4000,
                                  game_over="match lost"), KEY)
    open_ = score(MISSION, sks_run([]), KEY)
    assert lost["reward"] == 0.0 and lost["outcome"] == "lost" and lost["end_month"] == 6, lost
    assert open_["reward"] == 0.0 and open_["outcome"] == "unfinished" and open_["end_month"] == 18, open_


SPEED = {**SKS, "metric": "mission_months_left", "months": 24, "reward": "raw"}


def test_mission_speed_scores_months_left_at_the_win():
    early = score(SPEED, sks_run([("match_end", 5844, {"result": "won", "game_score": sc()})], months=7, end_tick=5844,
                                 game_over="match won", budget=19200), KEY)
    late = score(SPEED, sks_run([("match_end", 14034, {"result": "won", "game_score": sc()})], months=17, end_tick=14034,
                                game_over="match won", budget=19200), KEY)
    assert early["reward"] == 16.695 and early["outcome"] == "won" and early["gate"] == 1, early
    assert late["reward"] == 6.4575 and late["reward"] < early["reward"], late


def test_mission_speed_zero_unless_won():
    lost = score(SPEED, sks_run([("match_end", 4000, {"result": "lost", "game_score": sc()})], months=5, end_tick=4000,
                                game_over="match lost", budget=19200), KEY)
    open_ = score(SPEED, sks_run([], months=24, end_tick=19200, budget=19200), KEY)
    assert lost["reward"] == 0.0 and lost["gate"] == 0, lost
    assert open_["reward"] == 0.0 and open_["outcome"] == "unfinished", open_


def test_mission_win_after_your_lord_died_scores_zero():
    # trail-3 (a team mission): the game played on 3+ months after our lord died (tools/lord_death_check.py), so a team
    # win later must not count
    died = [("lord_died", 3000, {}), ("match_end", 5844, {"result": "won", "game_score": sc()})]
    speed = score(SPEED, sks_run(died, months=7, end_tick=5844, game_over="match won", budget=19200), KEY)
    outcome = score(MISSION, sks_run(died, months=7, end_tick=5844, game_over="match won"), KEY)
    assert speed["reward"] == 0.0 and outcome["reward"] == 0.0, (speed, outcome)


PARTIAL = {**SKS, "metric": "mission_partial", "months": 24, "reward": "raw"}


def partial_run(events=(), kills=300, enemy_hp=150000, **kw):
    score_at = lambda k: sc(earned=0, kills=kills, lords=0, months=k)
    log = sks_run(events, months=kw.pop("months", 24), score_at=score_at, budget=19200, end_tick=kw.pop("end_tick", 19200), **kw)
    entries = [json.loads(line) for line in open(log)]
    for e in entries:  # the bridge's month_end carries each enemy lord's hp
        if e.get("type") == "month_end":
            e["enemy_lord_hp"] = {"2": enemy_hp}
    return write_log([{k: v for k, v in e.items() if k not in ("mac", "seq", "prev")} for e in entries])


def test_mission_partial_counts_kills_and_lord_damage():
    assert score(PARTIAL, partial_run(kills=300), KEY)["raw"] == 3.0
    assert score(PARTIAL, partial_run(kills=300, enemy_hp=75000), KEY)["raw"] == 15.0
    assert score(PARTIAL, partial_run(kills=10 ** 6, enemy_hp=1), KEY)["raw"] < 48  # never as much as a win


def test_mission_partial_win_beats_every_non_win_and_loss_is_zero():
    won = [("match_end", 18400, {"result": "won", "game_score": sc()})]
    r = score(PARTIAL, partial_run(won, months=23, end_tick=18400, game_over="match won"), KEY)
    assert r["raw"] == 49.0 and r["outcome"] == "won", r
    died = [("lord_died", 3000, {}), ("match_end", 3200, {"result": "lost", "game_score": sc()})]
    assert score(PARTIAL, partial_run(died, months=4, end_tick=3200, game_over="match lost"), KEY)["reward"] == 0.0


if __name__ == "__main__":
    tests = [v for k, v in sorted(globals().items()) if k.startswith("test_")]
    for t in tests:
        t()
        print(f"ok {t.__name__}")
    print("SCORE-TESTS PASS")
