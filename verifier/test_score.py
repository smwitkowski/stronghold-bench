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
            "params": {"first": 13, "last": 36}, "months": 36, "ticks_per_month": 800, "pins": PINS}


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


def test_reward_is_normalized_between_nop_and_oracle():
    assert score(EXPECTED, run(food=lambda k: 15.0), KEY)["reward"] == 0.5
    assert score(EXPECTED, run(food=lambda k: 20.0), KEY)["reward"] == 1.0
    assert score(EXPECTED, run(food=lambda k: 5.0), KEY)["reward"] == 0.0


def test_reward_above_oracle_not_capped():
    assert score(EXPECTED, run(food=lambda k: 25.0), KEY)["reward"] == 1.5  # beat the oracle by half its margin


def test_incomplete_runs_rejected():
    rejects(run(end=False), "no end entry")
    rejects(run(end_tick=12000), "ended at tick 12000")
    rejects(run(months=35, end_tick=28800), "with 35 months")


def test_pinned_hashes_checked():
    for k in PINS:
        rejects(run(start={k: "tampered"}), k)


CRISIS = {**EXPECTED, "metric": "crisis_months_stable", "params": {"hold": 3, "months": 18}, "months": 18,
          "baseline": 0.0, "oracle": 12.0}


def crisis_run(month, events=()):
    """18 months; month(k) gives (popularity, food_stock, food_eaten)."""
    entries = [{"kind": "start", "scenario_sha256": "abc", "tick_budget": 14400, **PINS}]
    for k in range(1, 19):
        pop, stock, ate = month(k)
        entries.append({"kind": "event", "type": "month_end", "month": k, "tick": 800 * k, "popularity": pop,
                        "food_stock": stock, "food_eaten": ate})
    entries += [{"kind": "event", "type": t, "tick": 800 * 5} for t in events]
    entries.append({"kind": "end", "tick": 14400, "months": 18})
    return write_log(entries)


def test_crisis_stable_after_three_months_in_a_row():
    # stable from month 4; month 6 is a broken streak (popularity 49), so months 7-9 make it: 18 - 9 = 9
    r = score(CRISIS, crisis_run(lambda k: (49 if k < 4 or k == 6 else 60, 10, 5)), KEY)
    assert r["raw"] == 9.0 and r["reward"] == 0.75, r


def test_crisis_food_coverage_uses_real_eaten():
    # popularity is fine throughout, but stock < eaten until month 5, and the stores are empty in month 6
    r = score(CRISIS, crisis_run(lambda k: (80, 0 if k == 6 else 10 if k >= 5 else 4, 0 if k == 6 else 5)), KEY)
    assert r["raw"] == 18 - 9, r  # months 7, 8, 9
    # a tiny town that ate nothing in a month is still stable if food is in store
    assert score(CRISIS, crisis_run(lambda k: (80, 3, 0)), KEY)["raw"] == 15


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
    assert r["raw"] == 35.0 and r["reward"] == 0.875, r


def test_net_tax_floor_breach_scores_zero():
    r = score(TAX, tax_run(lambda k: (80.0, 0.0, 49.9 if k == 20 else 70)), KEY)
    assert r["raw"] == 0.0 and r["reward"] == 0.0, r


def test_net_tax_months_outside_window_ignored():
    # huge tax and a popularity collapse in months 1-12 change nothing
    r = score(TAX, tax_run(lambda k: (999.0, 0.0, 10) if k <= 12 else (40.0, 0.0, 50)), KEY)
    assert r["raw"] == 40.0 and r["reward"] == 1.0, r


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
    assert r["raw"] == 6.0 and r["reward"] == 1.0 and r["gate"] == 1, r
    r = score(SIEGE, siege_run([("siege_arrived", 1700), ("siege_defeated", 7200)]), KEY)
    assert r["raw"] == 3.0 and r["reward"] == 0.5, r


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


if __name__ == "__main__":
    tests = [v for k, v in sorted(globals().items()) if k.startswith("test_")]
    for t in tests:
        t()
        print(f"ok {t.__name__}")
    print("SCORE-TESTS PASS")
