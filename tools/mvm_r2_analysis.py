"""Predeclared R2 schedules and analysis; no game execution."""
import argparse
import json
import math
import random
from collections import Counter
from pathlib import Path

import mvm_rating

HAIKU = "llm:anthropic/claude-haiku-5.5"
LUNA = "llm:openai/gpt-6-luna"
MODELS = {"haiku": HAIKU, "luna": LUNA}
ANCHORS = ("rush", "castle2", "assault")
SCENARIO = "mvm-ltn-v4"
RESAMPLES = 10000


def generate_schedules(prefix="r2"):
    h2h, anchors = [], []
    def add(target, unit, seed, first, second, suffix):
        target.append(dict(match_id=unit + "-" + suffix, unit_id=unit, seed=seed,
                           scenario=SCENARIO, p1=first, p2=second))
    for seed in range(1, 21):
        unit = f"{prefix}-h2h-s{seed}"
        add(h2h, unit, seed, HAIKU, LUNA, "haiku-p1")
        add(h2h, unit, seed, LUNA, HAIKU, "luna-p1")
    for seed in range(1, 4):
        for model, policy in MODELS.items():
            for anchor in ANCHORS:
                unit = f"{prefix}-{model}-vs-{anchor}-s{seed}"
                add(anchors, unit, seed, policy, anchor, f"{model}-p1")
                add(anchors, unit, seed, anchor, policy, f"{anchor}-p1")
    return h2h, anchors


def sign_test(positive, negative):
    n = positive + negative
    if not n:
        return None
    return min(1.0, 2 * sum(math.comb(n, i) for i in range(min(positive, negative) + 1)) / 2**n)


def _validated(rows, schedule):
    expected = {r["match_id"]: r for r in schedule}
    success, errors = {}, 0
    for row in rows:
        if not isinstance(row, dict) or row.get("match_id") not in expected:
            raise ValueError("unknown or missing match_id")
        match_id = row["match_id"]
        if any(row.get(k) != v for k, v in expected[match_id].items()):
            raise ValueError(f"schedule mismatch: {match_id}")
        if "error" in row:
            errors += 1
            continue
        if match_id in success:
            raise ValueError(f"duplicate successful match: {match_id}")
        winner, reason, ticks = row.get("winner"), row.get("reason"), row.get("ticks")
        if type(winner) not in (int, type(None)) or winner not in (1, 2, None):
            raise ValueError(f"invalid winner: {match_id}")
        if reason not in ("lord dead", "both lords dead", "tick cap") or type(ticks) is not int or ticks < 0:
            raise ValueError(f"invalid result: {match_id}")
        if (reason == "lord dead" and winner is None) or (reason == "both lords dead" and winner is not None):
            raise ValueError(f"winner inconsistent with reason: {match_id}")
        success[match_id] = row
    return success, errors


def _seat(rows):
    counts = Counter(row["winner"] for row in rows)
    return {"seat1_wins": counts[1], "seat2_wins": counts[2], "draws": counts[None],
            "p_value": sign_test(counts[1], counts[2])}


def analyze(h2h_rows, anchor_rows):
    prefixes = {row["match_id"].split("-", 1)[0] for row in (*h2h_rows, *anchor_rows)
                if isinstance(row, dict) and isinstance(row.get("match_id"), str)
                and row["match_id"].startswith(("r2-", "r2b-"))}
    if len(prefixes) > 1:
        raise ValueError("mixed run prefixes")
    prefix = next(iter(prefixes), "r2")
    hs, ans = generate_schedules(prefix)
    h, he = _validated(h2h_rows, hs)
    a, ae = _validated(anchor_rows, ans)
    pairs, scores = [], []
    for seed in range(1, 21):
        unit = f"{prefix}-h2h-s{seed}"
        first, second = h.get(unit + "-haiku-p1"), h.get(unit + "-luna-p1")
        score = None
        if first is not None and second is not None:
            score = sum(0 if r["winner"] is None else (1 if r[f"p{r['winner']}"] == LUNA else -1)
                        for r in (first, second))
            scores.append(score)
        pairs.append({"seed": seed, "haiku_p1": first, "luna_p1": second,
                      "score": score, "complete": score is not None})
    pos = sum(s > 0 for s in scores)
    neg = sum(s < 0 for s in scores)
    p = sign_test(pos, neg)
    mean = sum(scores) / len(scores) if scores else None
    interval = None
    if scores:
        rng = random.Random(1)
        samples = [sum(rng.choice(scores) for _ in scores) / len(scores) for _ in range(RESAMPLES)]
        interval = [mvm_rating._percentile(samples, .025), mvm_rating._percentile(samples, .975)]
    conclusion = (f"The models are separated at alpha 0.05, with {'Luna' if pos > neg else 'Haiku'} ahead."
                  if p is not None and p < .05 else "The models are not separated at this sample size.")
    primary = dict(pairs=len(scores), nonzero_pairs=pos + neg, luna_positive=pos, haiku_positive=neg,
                   p_value=p, mean=mean, interval=interval, conclusion=conclusion)
    rows = list(h.values()) + list(a.values())
    rating = mvm_rating.rate(rows, anchor="castle2", resamples=RESAMPLES, seed=1)
    players = rating["players"]
    separated = [[x, y] for i, x in enumerate(players) for y in list(players)[i+1:]
                 if players[x]["high"] < players[y]["low"] or players[y]["high"] < players[x]["low"]]
    anchor_results = {}
    for name, model in MODELS.items():
        anchor_results[name] = {}
        for anchor in ANCHORS:
            c = Counter()
            for row in a.values():
                if {row["p1"], row["p2"]} != {model, anchor}:
                    continue
                w = row["winner"]
                c["draws" if w is None else "wins" if row[f"p{w}"] == model else "losses"] += 1
            anchor_results[name][anchor] = {k: c[k] for k in ("wins", "draws", "losses")}
    losses, opponent_losses = Counter(), Counter()
    lord_death_events = Counter()
    for row in rows:
        reason = row["reason"]
        if reason == "both lords dead":
            losses.update((row["p1"], row["p2"]))
            opponent_losses.update((row["p1"], row["p2"]))
            lord_death_events[reason] += 1
        elif reason == "lord dead":
            losses[row[f"p{3-row['winner']}"]] += 1
            opponent_losses[row[f"p{row['winner']}"]] += 1
            lord_death_events[reason] += 1
    draws = sum(r["winner"] is None for r in rows)
    outcomes = {"games": len(rows), "draws": draws, "draw_rate": draws / len(rows) if rows else None,
                "lord_losses": {name: losses[policy] for name, policy in MODELS.items()},
                "lord_kills": {name: opponent_losses[policy] for name, policy in MODELS.items()},
                "lord_death_events": {reason: lord_death_events[reason] for reason in ("lord dead", "both lords dead")},
                "tick_cap": sum(r["reason"] == "tick cap" for r in rows), "errors": he + ae,
                "h2h_errors": he, "anchor_errors": ae}
    return {"pairs": pairs, "primary": primary, "ratings": rating, "separated": separated,
            "anchor_results": anchor_results, "outcomes": outcomes,
            "seat_effect": {"all": _seat(rows), "h2h": _seat(list(h.values()))}}


def _fmt(value):
    return "not applicable" if value is None else str(value)


def markdown(report):
    out = ["# R2 analysis", "", "## Head-to-head pairs", "",
           "| Seed | Haiku seat 1: winner / reason / ticks | Luna seat 1: winner / reason / ticks | Pair score |",
           "|---:|---|---|---:|"]
    def game(row):
        if row is None:
            return "missing or error"
        winner = "draw" if row["winner"] is None else row[f"p{row['winner']}"]
        return f"{winner} / {row['reason']} / {row['ticks']}"
    for pair in report["pairs"]:
        out.append(f"| {pair['seed']} | {game(pair['haiku_p1'])} | {game(pair['luna_p1'])} | {_fmt(pair['score'])} |")
    p = report["primary"]
    out += ["", "Incomplete pairs are excluded from the primary tests.", "", "## Primary", "",
            f"Complete pairs: {p['pairs']}; non-zero: {p['nonzero_pairs']}; Luna-positive: {p['luna_positive']}; Haiku-positive: {p['haiku_positive']}.",
            f"Exact two-sided sign-test p: {_fmt(p['p_value'])}; mean pair score: {_fmt(p['mean'])}; 95% pair bootstrap interval: {_fmt(p['interval'])}.", p['conclusion'], "", "## Bradley–Terry ratings", "",
            "| Player | Rating | 95% interval | Games | W/D/L |", "|---|---:|---|---:|---|"]
    for name, x in report["ratings"]["players"].items():
        out.append(f"| {name} | {x['rating']:.2f} | [{x['low']:.2f}, {x['high']:.2f}] | {x['games']} | {x['wins']}/{x['draws']}/{x['losses']} |")
    out += ["", "Non-overlapping intervals: " + (", ".join(f"{a} vs {b}" for a,b in report["separated"]) or "none"), "", "## Model vs anchor", "", "| Model | Anchor | W/D/L |", "|---|---|---|"]
    for model, anchors in report["anchor_results"].items():
        for anchor, x in anchors.items():
            out.append(f"| {model} | {anchor} | {x['wins']}/{x['draws']}/{x['losses']} |")
    o = report["outcomes"]
    out += ["", "## Outcomes", "", f"Games: {o['games']}; draws: {o['draws']}; draw rate: {_fmt(o['draw_rate'])}; tick cap: {o['tick_cap']}; error rows excluded: {o['errors']}.",
            f"Lord-death games: {o['lord_death_events']['lord dead']} with one lord dead, {o['lord_death_events']['both lords dead']} with both lords dead.",
            f"Lord kills (opponent-lord deaths): Haiku {o['lord_kills']['haiku']}, Luna {o['lord_kills']['luna']}; own lord losses: Haiku {o['lord_losses']['haiku']}, Luna {o['lord_losses']['luna']}. Both-lord deaths count for each participant; these counts do not establish causal kill credit.", "", "## Seat effect", ""]
    for name, x in report["seat_effect"].items():
        out.append(f"{name}: seat 1 wins {x['seat1_wins']}; seat 2 wins {x['seat2_wins']}; draws {x['draws']}; exact two-sided decisive-game p: {_fmt(x['p_value'])}.")
    return "\n".join(out) + "\n"


def _read(path):
    with open(path) as f:
        return [json.loads(line) for line in f if line.strip()]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    s = sub.add_parser("schedules")
    s.add_argument("--out-dir", default="tools/schedules")
    s.add_argument("--check", action="store_true")
    r = sub.add_parser("report")
    r.add_argument("--h2h", required=True)
    r.add_argument("--anchors", required=True)
    r.add_argument("--json")
    rows_parser = sub.add_parser("rows", help="summarize finished rows in a results JSONL file")
    rows_parser.add_argument("path", help="path to results.jsonl")
    args = parser.parse_args()
    if args.command == "schedules":
        schedules = generate_schedules()
        directory = Path(args.out_dir)
        if not args.check:
            directory.mkdir(parents=True, exist_ok=True)
        for name, rows in zip(("r2-h2h.json", "r2-anchors.json"), schedules):
            path = directory / name
            if args.check:
                if json.loads(path.read_text()) != rows:
                    raise ValueError(f"schedule mismatch: {path}")
            else:
                path.write_text(json.dumps(rows, indent=2) + "\n")
        if args.check:
            print("SCHEDULES OK h2h=40 units=20 anchors=36")
    elif args.command == "rows":
        rows = _read(args.path)
        finished = [row for row in rows if "error" not in row]
        images = sorted({row["image"] for row in rows if row.get("image") is not None})
        print(f"finished rows: {len(finished)}")
        print(f"error rows: {len(rows) - len(finished)}")
        print(f"images: {json.dumps(images)}")
        print(f"draws: {sum('winner' in row and row['winner'] is None for row in finished)}")
    else:
        report = analyze(_read(args.h2h), _read(args.anchors))
        print(markdown(report), end="")
        if args.json:
            Path(args.json).write_text(json.dumps(report, indent=2, allow_nan=False) + "\n")


if __name__ == "__main__":
    main()
