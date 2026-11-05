"""Score a run from the bridge's signed log.
Usage: score.py <expected.json> <log.jsonl> <reward.json> [<log key file>]

Trusts nothing but the log: checks the HMAC chain, the scenario hash and every pinned start-record field
(exe, UCP3, module, save), requires a complete run when the task sets "months" (a signed end entry at
tick == budget after exactly that many month_end events), then recomputes the task metric.

For the real tasks (expected.json "reward": "raw") the reward is the metric itself, in the game's own units (food a
month, gold a month, months left, skirmish points): no nop subtraction, no ceiling, no oracle in the formula
(docs/program.md, "Scoring decision"); a run that fails its gate scores 0. The dev simulator tasks keep
(raw - baseline) / (oracle - baseline). Diagnostics (raw value, gate, validity, completeness, the difference from the nop fixture and,
where the task has one, the fraction of a theoretical bound) go to details.json next to reward.json; Harbor averages
every key of reward.json, so it holds only the reward.
"""
import hashlib
import hmac
import json
import sys


def read_log(path, key):
    entries, prev = [], ""
    with open(path) as f:
        for i, line in enumerate(f):
            e = json.loads(line)
            mac = e.pop("mac")
            good = hmac.new(key, json.dumps(e, sort_keys=True).encode(), hashlib.sha256).hexdigest()
            if e["seq"] != i or e["prev"] != prev or not hmac.compare_digest(mac, good):
                raise ValueError(f"log chain broken at line {i}")
            prev = mac
            entries.append(e)
    return entries


def peak_food(months, events, start, p):
    return max((m["food_produced"] for m in months), default=0.0), not events.get("game_over")


def mean_food_13_36(months, events, start, p):
    """Food delivered per month, averaged over months first..last (1-based, inclusive; 13..36 by default)."""
    p = {"first": 13, "last": 36, **p}
    window = [m["food_produced"] for m in months if p["first"] <= m["month"] <= p["last"]]
    if len(window) != p["last"] - p["first"] + 1:
        raise ValueError(f"months {p['first']}..{p['last']} not all in the log")
    return sum(window) / len(window), not events.get("game_over")


def peak_tax_floor(months, events, start, p):
    floor_ok = all(m["popularity"] >= p["popularity_floor"] for m in months)
    return max((m["tax_income"] for m in months), default=0.0), floor_ok and not events.get("game_over")


def crisis_stable(months, events, start, p):
    """Months left in the budget once popularity >= 50 and a month of food in store held for `hold` months."""
    streak = 0
    for m in months:
        ok = m["popularity"] >= 50 and m["food_need"] > 0 and m["food_stock"] >= m["food_need"]
        streak = streak + 1 if ok else 0
        if streak == p["hold"]:
            return float(p["months"] - m["month"]), not events.get("game_over")
    return 0.0, False


def crisis_months_stable(months, events, start, p):
    """Real crisis recovery: months of the horizon left once the town was stable `hold` months in a row.
    A month is stable when popularity >= 50, the town is fed (rations not "none") and the stores are not empty and
    hold at least the food actually eaten that month (bench-bridge eat counter). The recovery must last: every later
    month must be stable too (a town that stops feeding or starves after its streak has not recovered; Astra review
    2026-11-05). Never stable scores 0."""
    p = {"hold": 3, "popularity": 50, **p}
    stable = lambda m: (m["popularity"] >= p["popularity"] and m.get("rations") != "none"
                        and m["food_stock"] >= max(m["food_eaten"], 1))
    streak = 0
    for i, m in enumerate(months):
        streak = streak + 1 if stable(m) else 0
        if streak == p["hold"]:
            lasts = all(stable(n) for n in months[i + 1:])
            return float(p["months"] - m["month"]), lasts and not events.get("game_over")
    return 0.0, not events.get("game_over")


def net_tax_floor(months, events, start, p):
    """Real tax: mean net tax per month over months first..last (tax the game paid into the treasury minus
    bribes it took out, both bench-bridge counters), if popularity was at least `floor` at the end of every
    one of those months; otherwise 0. Months before the window do not count either way."""
    p = {"floor": 50, **p}
    window = [m for m in months if p["first"] <= m["month"] <= p["last"]]
    if len(window) != p["last"] - p["first"] + 1:
        raise ValueError(f"months {p['first']}..{p['last']} not all in the log")
    alive = not events.get("game_over")
    if any(m["popularity"] < p["floor"] for m in window):
        return 0.0, alive
    return sum(m["tax_receipts"] - m["bribes_paid"] for m in window) / len(window), alive


def siege_defense(months, events, start, p):
    """Real siege: months of the horizon left when the last attacker died (siege_defeated, read from the unit array on a
    fixed tick grid), if the run's lord never died. A lord that died, or attackers still alive at the horizon, score 0."""
    won, arrived = events.get("siege_defeated"), events.get("siege_arrived")
    if events.get("lord_died") or not won or not arrived or won["tick"] < arrived["tick"]:
        return 0.0, False
    return (start["tick_budget"] - won["tick"]) / p.get("ticks_per_month", 800), True


def skirmish_win(months, events, start, p):
    """Real skirmish: months of the horizon left when the CPU lord's starting lord died (enemy_lord_died, read from the unit
    array on a fixed tick grid), if your own starting lord never died. A CPU lord still alive at the horizon, or your lord
    dying at any point, scores 0."""
    won = events.get("enemy_lord_died")
    if events.get("lord_died") or not won:
        return 0.0, False
    return (start["tick_budget"] - won["tick"]) / p.get("ticks_per_month", 800), True


def sk_formula(earned, bpts, kills, lords, months):
    """ComputeSkMasterScore's arithmetic (0x004D5780), as bridge/real_game.py's sk_formula: (earned/10 + 100*buildings
    + kills) * (1 + lord kills/4) * 200 / (200 + months), with C integer division."""
    def cdiv(a, b):
        q = abs(a) // abs(b)
        return q if (a >= 0) == (b > 0) else -q
    base = cdiv(earned, 10) + 100 * bpts + kills
    base += cdiv(lords * base, 4)
    return cdiv(base * 200, max(1, months) + 200)


def skirmish_score(months, events, start, p):
    """Real skirmish: the game's own skirmish score (its end-screen ranking, ComputeSkMasterScore) with market sales taken
    out of the gold earned, recomputed from the inputs the bridge logged: at the match end if the game ended the match,
    else at the horizon's last month. 0 if your starting lord died at any point."""
    if events.get("lord_died"):
        return 0.0, False
    end = events.get("match_end")
    sc = end["game_score"] if end else months[-1]["game_score"] if months else None
    if sc is None:
        return 0.0, False
    return float(sk_formula(sc["gold_earned"] - sc["market_sales"], sc["building_points"], sc["kill_points"],
                            sc["lord_kills"], sc["months"])), True


def mission_outcome(months, events, start, p):
    """Built-in mission demo (tasks-dev/trail-1, campaign-1): 1 if the game itself ended the mission as won (the bridge's
    match_end), else 0. Not calibrated; mission_details() reports the outcome, end month and the game's score inputs."""
    end = events.get("match_end")  # in a team mission (trail-3) the game plays on after your lord dies: that scores 0 here
    return (1.0 if end and end["result"] == "won" and not events.get("lord_died") else 0.0), True


def mission_months_left(months, events, start, p):
    """Built-in mission, faster wins score higher: game months left of the tick budget when the game itself ended the
    mission as won ((budget - win tick) / 800, so a win at tick 5844 of 19200 scores 16.695); 0 if lost or unfinished,
    or if your lord died (in a team mission the game plays on and your ally may still win)."""
    end = events.get("match_end")
    if not end or end["result"] != "won" or events.get("lord_died"):
        return 0.0, False
    return (start["tick_budget"] - end["tick"]) / p.get("ticks_per_month", 800), True


def mission_partial(months, events, start, p):
    """Built-in mission with partial credit (trail-22): a win scores 48 + game months left ((budget - win tick) / 800),
    above anything a run without a win can reach. Your lord dying scores 0. Otherwise, at the horizon's last month:
    kill points / 100 (at most 24) plus 24 times the share of the enemy lords' hp you took off (each lord starts at
    lord_hp, 150000), so a run without a win scores under 48."""
    if events.get("lord_died"):
        return 0.0, False
    end = events.get("match_end")
    if end and end["result"] == "won":
        return 48 + (start["tick_budget"] - end["tick"]) / p.get("ticks_per_month", 800), True
    if end or not months:
        return 0.0, False
    last, full = months[-1], p.get("lord_hp", 150000)
    hps = list((last.get("enemy_lord_hp") or {}).values())
    damage = sum(full - min(full, h) for h in hps) / (full * len(hps)) if hps else 0.0
    kills = min(24.0, last["game_score"]["kill_points"] / p.get("kills_per_point", 100))
    return kills + 24 * damage, True


def mission_details(months, events, start):
    end = events.get("match_end")
    sc = end["game_score"] if end else months[-1].get("game_score") if months else None
    return {"outcome": end["result"] if end else "unfinished",
            "end_month": (end["tick"] // 800 + 1) if end else len(months), "end_tick": end["tick"] if end else start["tick_budget"],
            "game_score": sk_formula(sc["gold_earned"], sc["building_points"], sc["kill_points"], sc["lord_kills"], sc["months"])
            if sc else None, "game_score_inputs": sc}


def defense(months, events, start, p):
    won = events.get("siege_defeated")
    if not won or events.get("lord_died"):
        return 0.0, False
    return won["gold"] / start["gold"], True


METRICS = {f.__name__: f for f in (peak_food, mean_food_13_36, peak_tax_floor, crisis_stable, crisis_months_stable,
                                    net_tax_floor, siege_defense, skirmish_win, skirmish_score, mission_outcome, mission_months_left,
                                    mission_partial, defense)}


def check_complete(entries, start, n_months, ticks_per_month):
    """The run went to the horizon: month k closed at tick k*ticks_per_month for k = 1..n_months, and the
    last entry is the signed end record at tick == budget. A skirmish the game itself ended (a lord died: the bridge
    logged match_end and stopped the clock) is complete at the match_end tick, with every month before it closed."""
    end = entries[-1]
    if end["kind"] != "end":
        raise ValueError("incomplete run: no end entry")
    ended = [e for e in entries if e["kind"] == "event" and e["type"] == "match_end"]
    if ended and end.get("game_over") in ("match won", "match lost") and end["tick"] == ended[0]["tick"] < start["tick_budget"]:
        n_months = end["tick"] // ticks_per_month
        if end["months"] != n_months:
            raise ValueError(f"incomplete run: match ended at tick {end['tick']} with {end['months']} months")
    elif end["tick"] != start["tick_budget"] or end["months"] != n_months:
        raise ValueError(f"incomplete run: ended at tick {end['tick']} with {end['months']} months")
    months = [e for e in entries if e["kind"] == "event" and e["type"] == "month_end"]
    if [(m["month"], m["tick"]) for m in months] != [(k, k * ticks_per_month) for k in range(1, n_months + 1)]:
        raise ValueError("incomplete run: month_end events are not the exact month buckets")


def score(expected, log_path, key):
    entries = read_log(log_path, key)
    start = entries[0]
    if start["kind"] != "start" or start["scenario_sha256"] != expected["scenario_sha256"]:
        raise ValueError("wrong scenario loaded")
    if "seed" in expected and start.get("seed") != expected["seed"]:  # SEED can override the scenario's seed
        raise ValueError(f"start record seed is {start.get('seed')!r}, expected {expected['seed']!r}")
    for k, v in expected.get("pins", {}).items():
        if start.get(k) != v:
            raise ValueError(f"start record {k} is {start.get(k)!r}, expected {v!r}")
    if "months" in expected:
        check_complete(entries, start, expected["months"], expected["ticks_per_month"])
    evs = [e for e in entries if e["kind"] == "event" and e["tick"] <= start["tick_budget"]]
    months = [e for e in evs if e["type"] == "month_end"]
    firsts = {}
    for e in evs:
        firsts.setdefault(e["type"], e)
    raw, gate = METRICS[expected["metric"]](months, firsts, start, expected.get("params", {}))
    if expected.get("reward") == "raw":  # real tasks: game units; net tax losses earn nothing
        reward = max(0.0, raw) if gate else 0.0
    else:  # the dev simulator track keeps its oracle-normalized reward (the oracle's worst seed is 1.0)
        base, best = expected["baseline"], expected["oracle"]
        reward = max(0.0, (raw - base) / (best - base)) if gate else 0.0
    out = {"reward": round(reward, 4), "raw": round(raw, 4), "gate": int(gate), "months": len(months),
           "rejected_commands": sum(1 for e in entries if e["kind"] == "command" and not e["ok"]),
           "delta_vs_nop": round(reward - expected["baseline"], 4),  # the idle (nop) fixture's raw value
           "seed": start.get("seed"), "run_id": start.get("run_id"), "bridge_sha256": start.get("bridge_sha256")}
    if "bound" in expected:  # a theoretical upper bound, not an attainable optimum
        out["fraction_of_bound"] = round(reward / expected["bound"], 4)
    if "months" in expected:
        out["complete"] = 1
    if expected["metric"] in ("mission_outcome", "mission_months_left", "mission_partial"):
        out.update(mission_details(months, firsts, start))
    if expected["metric"] in ("skirmish_score", "skirmish_win"):  # the win and the game's own score, side by side
        end = firsts.get("match_end")
        out["won"] = int(bool(end) and end.get("winner") == 1)
        sc = end.get("game_score") if end else months[-1].get("game_score") if months else None
        out["building_points"] = sc and sc["building_points"]
        out["game_score"] = sc and skirmish_score(months, firsts, start, {})[0]
    return out


if __name__ == "__main__":
    import os
    exp_path, log_path, out_path = sys.argv[1:4]
    expected = json.load(open(exp_path))
    try:
        key = open(sys.argv[4]).read().strip() if len(sys.argv) > 4 else expected["log_key"]
        result = {**score(expected, log_path, key.encode()), "valid": 1}
    except Exception as e:  # missing or tampered log scores zero
        print(f"invalid run: {e!r}", file=sys.stderr)
        result = {"reward": 0.0, "valid": 0, "error": repr(e)[:300]}
    json.dump({"reward": result["reward"]}, open(out_path, "w"))
    json.dump(result, open(os.path.join(os.path.dirname(os.path.abspath(out_path)), "details.json"), "w"))
    print(json.dumps(result))
