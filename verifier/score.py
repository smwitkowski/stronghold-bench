"""Score a run from the bridge's signed log. Usage: score.py <expected.json> <log.jsonl> <reward.json>

Trusts nothing but the log: checks the HMAC chain and the scenario hash, then
recomputes the task metric from month_end and siege events.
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


def defense(months, events, start, p):
    won = events.get("siege_defeated")
    if not won or events.get("lord_died"):
        return 0.0, False
    return won["gold"] / start["gold"], True


METRICS = {f.__name__: f for f in (peak_food, peak_tax_floor, crisis_stable, defense)}


def score(expected, log_path, key):
    entries = read_log(log_path, key)
    start = entries[0]
    if start["kind"] != "start" or start["scenario_sha256"] != expected["scenario_sha256"]:
        raise ValueError("wrong scenario loaded")
    evs = [e for e in entries if e["kind"] == "event" and e["tick"] <= start["tick_budget"]]
    months = [e for e in evs if e["type"] == "month_end"]
    firsts = {}
    for e in evs:
        firsts.setdefault(e["type"], e)
    raw, gate = METRICS[expected["metric"]](months, firsts, start, expected.get("params", {}))
    base, best = expected["baseline"], expected["oracle"]
    reward = max(0.0, min(1.0, (raw - base) / (best - base))) if gate else 0.0
    return {"reward": round(reward, 4), "raw": round(raw, 4), "gate": int(gate), "months": len(months),
            "rejected_commands": sum(1 for e in entries if e["kind"] == "command" and not e["ok"])}


if __name__ == "__main__":
    exp_path, log_path, out_path = sys.argv[1:4]
    expected = json.load(open(exp_path))
    try:
        result = {**score(expected, log_path, expected["log_key"].encode()), "valid": 1}
    except Exception as e:  # missing or tampered log scores zero
        print(f"invalid run: {e!r}", file=sys.stderr)
        result = {"reward": 0.0, "valid": 0}
    json.dump(result, open(out_path, "w"))
    print(json.dumps(result))
