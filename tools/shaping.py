"""Partial (shaped) training rewards for tools/rl_env.py: potential-based shaping (Ng, Harada and Russell 1999).

potential(exp, start, months, events) is an estimate of how the task is going, from the month records and events so
far. The env pays bonus = potential(now) - potential(before) each step, and on the last step potential is 0 and the
verifier's score is paid, so with no discount a whole episode's shaped rewards add up to exactly the benchmark score:
shaping moves credit earlier, it never changes what the best play is. Never written to the signed log; never scored.
Designs and the hacks each one blocks: docs/reviews/2026-10-31-shaping-{astra,opus}.md.

python3 tools/shaping.py LOG.jsonl... [--task T]    replay saved logs offline: potential by month, and the totals check
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "verifier"))
from score import METRICS, sk_formula  # noqa: E402


def clip(x):
    return min(1.0, max(0.0, x))


def firsts_of(events):
    out = {}
    for e in events:
        out.setdefault(e["type"], e)
    return out


def food(exp, start, months, ev, p):
    """Food delivered so far in the scored window, as its share of the window mean, plus a small signal from the latest
    three months so the setup months (before 13) are not silent. Stock and purchases earn nothing (delivery counter)."""
    p = {"first": 13, "last": 36, **p}
    n = p["last"] - p["first"] + 1
    credited = sum(m["food_produced"] for m in months if p["first"] <= m["month"] <= p["last"]) / n
    recent = months[-3:]
    return credited + 0.1 * (sum(m["food_produced"] for m in recent) / len(recent) if recent else 0.0)


def tax(exp, start, months, ev, p):
    """Net tax so far in the window, plus a bounded reserve for keeping taxpayers happy above the floor; 0 for good once
    a scored month ends under the floor."""
    p = {"floor": 50, **p}
    window = [m for m in months if p["first"] <= m["month"] <= p["last"]]
    if any(m["popularity"] < p["floor"] for m in window):
        return 0.0
    net = sum(m["tax_receipts"] - m["bribes_paid"] for m in window) / (p["last"] - p["first"] + 1)
    last = months[-1] if months else None
    reserve = 4 * clip(last["population"] / 40) * clip((last["popularity"] - p["floor"]) / 50) if last else 0.0
    return net + reserve


def crisis(exp, start, months, ev, p):
    """Before the first stable streak: closeness to a stable month and the streak so far, scaled by the months it would
    still be worth. Once the streak holds: the verifier's own value, which drops to 0 for good if the town relapses."""
    p = {"hold": 3, "popularity": 50, **p}
    if not months:
        return 0.0
    raw, gate = METRICS["crisis_months_stable"](months, ev, start, p)
    if raw:
        return raw if gate else 0.0
    m, streak = months[-1], 0
    for n in reversed(months):
        if n["popularity"] >= p["popularity"] and n.get("rations") != "none" and n["food_stock"] >= max(n["food_eaten"], 1):
            streak += 1
        else:
            break
    fed = 0.0 if m.get("rations") == "none" else clip(m["food_stock"] / max(m["food_eaten"], 1))
    return (p["months"] - m["month"]) * (clip(m["popularity"] / p["popularity"]) * fed + streak / p["hold"]) / 2


def siege(exp, start, months, ev, p):
    """After the siege arrives: the share of attackers dead, times the months it would still be worth. Once defeated:
    the verifier's value. 0 before arrival (nothing to defend yet) and for good if your lord dies."""
    if ev.get("lord_died") or "siege_arrived" not in ev:
        return 0.0
    if "siege_defeated" in ev:
        return METRICS["siege_defense"](months, ev, start, p)[0]
    arrived = ev["siege_arrived"]
    after = [m for m in months if m["tick"] >= arrived["tick"]]
    left = after[-1]["enemy_army"] if after else arrived["attackers"]
    now = months[-1]["tick"] if months else arrived["tick"]
    return (start["tick_budget"] - now) / 800 * clip(1 - left / max(arrived["attackers"], 1))


def skirmish(exp, start, months, ev, p):
    """The game's own skirmish score as it stands (the verifier's formula on the latest month); 0 if your lord died."""
    if not months and "match_end" not in ev:
        return 0.0
    raw, gate = METRICS["skirmish_score"](months, ev, start, p)
    return max(0.0, raw) if gate else 0.0


def mission(exp, start, months, ev, p):
    """Built-in missions: the mean share of the enemy lords' health taken, times the months left for the speed score.
    0 for good if your lord died (an ally winning later does not count). campaign-1: gold toward its 450 goal."""
    if ev.get("lord_died") or not months:
        return 0.0
    if exp["scenario"].startswith("campaign"):
        return clip(months[-1]["gold"] / 450)
    hp = {}
    for m in months:
        for pl, h in (m.get("enemy_lord_hp") or {}).items():
            hp.setdefault(pl, [h, h])[1] = h  # [first seen, latest]
    dead = {str(e["player"]) for e in ev.get("_all", []) if e["type"] == "enemy_lord_died"}
    if not hp and not dead:
        return 0.0
    taken = [1.0 if pl in dead else clip(1 - now / max(first, 1)) for pl, (first, now) in hp.items()]
    taken += [1.0 for pl in dead - hp.keys()]
    d = sum(taken) / len(taken)
    if exp["metric"] == "mission_months_left":
        return (start["tick_budget"] - months[-1]["tick"]) / 800 * d
    return d


POTENTIALS = {"mean_food_13_36": food, "net_tax_floor": tax, "crisis_months_stable": crisis, "siege_defense": siege,
              "skirmish_score": skirmish, "mission_outcome": mission, "mission_months_left": mission}


def potential(exp, start, events):
    """events: every game event so far (the signed log's event entries, or the env's events() reads)."""
    events = [e for e in events if e.get("tick", 0) <= start["tick_budget"]]
    months = [e for e in events if e["type"] == "month_end"]
    ev = firsts_of(events)
    if ev.get("game_over") and exp["metric"] not in ("mission_outcome", "mission_months_left"):
        return 0.0  # town abandoned: every economy gate fails
    ev["_all"] = events
    fn = POTENTIALS.get(exp["metric"])
    return float(fn(exp, start, months, ev, exp.get("params", {}))) if fn else 0.0


def replay(exp, log, step_months=1):
    """Shaped rewards of a finished signed log, one step per `step_months` months, and the benchmark score."""
    start = log[0]
    evs = [e for e in log if e["kind"] == "event"]
    months = [e for e in evs if e["type"] == "month_end"]
    marks = [m["seq"] for m in months][step_months - 1::step_months]
    phis, steps = [0.0], []
    for mark in marks:
        phis.append(potential(exp, start, [e for e in evs if e["seq"] <= mark]))
    raw, gate = METRICS[exp["metric"]](months, firsts_of(e for e in evs if e["tick"] <= start["tick_budget"]),
                                       start, exp.get("params", {}))
    final = max(0.0, raw) if gate else 0.0
    steps = [b - a for a, b in zip(phis, phis[1:])] + [final - phis[-1]]  # last step: potential to 0, score paid
    return phis[1:], steps, final


if __name__ == "__main__":
    import argparse
    import json
    ap = argparse.ArgumentParser()
    ap.add_argument("logs", nargs="+")
    ap.add_argument("--task", help="tasks/<T> (default: from the log's scenario)")
    a = ap.parse_args()
    root = Path(__file__).resolve().parent.parent
    for path in a.logs:
        if path.endswith(".json"):  # a month-record file (tools/real_smoke.py run --out): month_end events only
            evs = json.load(open(path))
            task = a.task or Path(path).name.rsplit("-", 1)[0]
        else:
            evs = [json.loads(line) for line in open(path)]
            task = a.task or evs[0]["scenario"]
        tdir = next(d for d in (root / "tasks" / task, root / "tasks-dev" / task) if d.exists())
        exp = json.loads((tdir / "tests/expected.json").read_text())
        log = evs if evs[0]["kind"] == "start" else [{"kind": "start", "tick_budget": exp["months"] * exp["ticks_per_month"]}, *evs]
        totals = []
        for k in (1, 2, 5):  # the same game split into different step sizes must pay the same total
            phis, steps, final = replay(exp, log, k)
            totals.append(round(sum(steps), 6))
            if k == 1:
                print(f"{path}\n  potential by month: {' '.join(f'{x:.2f}' for x in phis)}\n  score {final}")
        ok = len(set(totals)) == 1 and abs(totals[0] - final) < 1e-6
        print(f"  shaped total {totals[0]} (step sizes 1/2/5 months: {totals}) {'OK' if ok else 'MISMATCH'}")
