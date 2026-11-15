"""General head-to-head analysis of league results and lost model turns."""
import argparse
from collections import Counter, defaultdict
import json
from pathlib import Path
import random
import re

import mvm_r2_analysis as r2
import mvm_rating
import mvm_replay

LOST = re.compile(r"(?<![\w.-])([\w.-]+) player ([12]) turn (\d+) LOST TURN:")


def lost_turns(rows, league_log, logs_dir, key):
    lost = defaultdict(list)
    for match, seat, turn in LOST.findall(league_log):
        lost[(match, int(seat))].append(int(turn))
    result = []
    for row in rows:
        if "error" in row:
            continue
        match = row["match_id"]
        entries = r2._read(logs_dir / (match + ".jsonl"))
        mvm_replay.verify(entries, key)
        starts = [e for e in entries if e.get("kind") == "mvm_start"]
        if len(starts) != 1 or starts[0].get("input_history_complete") is not True:
            raise ValueError(f"missing complete input history: {match}")
        # The signed referee input history records each submitted end_turn.
        turns = Counter(e.get("player") for e in entries if e.get("kind") == "input" and e.get("cmd") == "end_turn")
        for seat in (1, 2):
            n = len(lost[(match, seat)])
            total = turns[seat]
            if not total or n > total:
                raise ValueError(f"missing or inconsistent turn count: {match} player {seat}")
            result.append(dict(match_id=match, seat=seat, policy=row[f"p{seat}"], lost=n,
                               turns=total, share=n / total, excluded=n / total > .05))
    return result


def analyze(rows, lost, a, b):
    if a == b:
        raise ValueError("policies must differ")
    excluded = {x["match_id"] for x in lost if x["excluded"]}
    games = []
    seen = set()
    for row in rows:
        if "error" in row:
            continue
        mid = row["match_id"]
        if mid in seen:
            raise ValueError(f"duplicate match: {mid}")
        seen.add(mid)
        if {row["p1"], row["p2"]} != {a, b}:
            raise ValueError(f"unexpected policies: {mid}")
        if "winner" not in row or type(row["winner"]) not in (int, type(None)) or row["winner"] not in (1, 2, None):
            raise ValueError(f"invalid winner: {mid}")
        if mid not in excluded:
            games.append(row)
    grouped = defaultdict(dict)
    for row in rows:
        if "seed" in row:
            grouped[row["seed"]]
    for row in games:
        group = grouped[row["seed"]]
        if row["p1"] in group:
            raise ValueError(f"duplicate seat order for seed {row['seed']}")
        group[row["p1"]] = row
    pairs, scores = [], []
    for seed, group in sorted(grouped.items()):
        first, second = group.get(a), group.get(b)
        score = None
        if first and second:
            score = sum(0 if r["winner"] is None else 1 if r[f"p{r['winner']}"] == a else -1 for r in (first, second))
            scores.append(score)
        pairs.append(dict(seed=seed, a_p1=first, b_p1=second, score=score))
    pos, neg = sum(s > 0 for s in scores), sum(s < 0 for s in scores)
    p = r2.sign_test(pos, neg)
    interval = None
    if scores:
        rng = random.Random(1)
        samples = [sum(rng.choice(scores) for _ in scores) / len(scores) for _ in range(10000)]
        interval = [mvm_rating._percentile(samples, .025), mvm_rating._percentile(samples, .975)]
    conclusion = (f"{a if pos > neg else b} is ahead at alpha 0.05." if p is not None and p < .05
                  else "The policies are not separated at this sample size.")
    kills = Counter()
    for row in games:
        if row["reason"] == "both lords dead":
            kills.update((a, b))
        elif row["reason"] == "lord dead":
            kills[row[f"p{row['winner']}"]] += 1
    draws = sum(row["winner"] is None for row in games)
    return dict(lost=lost, pairs=pairs, primary=dict(complete_pairs=len(scores), nonzero_pairs=pos+neg,
                a_positive=pos, b_positive=neg, p_value=p, mean=sum(scores)/len(scores) if scores else None,
                interval=interval, conclusion=conclusion),
                ratings=mvm_rating.rate(games, anchor=b, resamples=10000, seed=1) if games else None,
                seat_effect=r2._seat(games), outcomes=dict(games=len(games), draws=draws,
                draw_rate=draws/len(games) if games else None, lord_kills={a:kills[a], b:kills[b]}))


def lost_table(rows):
    out = ["| Match | Seat | Policy | Lost | Turns | Share | Excluded |", "|---|---:|---|---:|---:|---:|---|"]
    for x in rows:
        out.append(f"| {x['match_id']} | {x['seat']} | {x['policy']} | {x['lost']} | {x['turns']} | {x['share']:.2%} | {'yes' if x['excluded'] else 'no'} |")
    return "\n".join(out)


def markdown(report):
    out = ["# Head-to-head analysis", "", "## Lost turns", "", lost_table(report['lost']), "",
           "Games with either seat above 5% lost turns are excluded.", "", "## Pairs", "",
           "| Seed | A seat 1 | B seat 1 | A wins − B wins |", "|---:|---|---|---:|"]
    def game(row):
        if row is None:
            return "missing or excluded"
        winner = "draw" if row['winner'] is None else row[f"p{row['winner']}"]
        return f"{winner} / {row['reason']} / {row['ticks']}"
    for x in report['pairs']:
        out.append(f"| {x['seed']} | {game(x['a_p1'])} | {game(x['b_p1'])} | {r2._fmt(x['score'])} |")
    p = report['primary']; o = report['outcomes']; s = report['seat_effect']
    out += ["", f"Complete pairs: {p['complete_pairs']}; nonzero: {p['nonzero_pairs']}; A-positive: {p['a_positive']}; B-positive: {p['b_positive']}.",
            f"Exact two-sided sign-test p: {r2._fmt(p['p_value'])}; mean pair score: {r2._fmt(p['mean'])}; 95% pair bootstrap interval: {r2._fmt(p['interval'])}.", p['conclusion'], "", "## Bradley–Terry ratings", "",
            "| Policy | Rating | 95% interval | Games | W/D/L |", "|---|---:|---|---:|---|"]
    if report['ratings'] is None:
        out.append('| No eligible games | — | — | 0 | — |')
    for name, x in (report['ratings']['players'] if report['ratings'] else {}).items():
        out.append(f"| {name} | {x['rating']:.2f} | [{x['low']:.2f}, {x['high']:.2f}] | {x['games']} | {x['wins']}/{x['draws']}/{x['losses']} |")
    out += ["", f"Games: {o['games']}; draws: {o['draws']}; draw rate: {r2._fmt(o['draw_rate'])}.",
            f"Lord kills (opponent-lord deaths, not causal credit): {o['lord_kills']}.",
            f"Seat effect: seat 1 wins {s['seat1_wins']}; seat 2 wins {s['seat2_wins']}; draws {s['draws']}; exact two-sided p: {r2._fmt(s['p_value'])}."]
    return "\n".join(out) + "\n"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest='command', required=True)
    for name in ('report', 'lost'):
        p = sub.add_parser(name)
        p.add_argument('--results', required=True)
        p.add_argument('--league-log', required=True)
        if name == 'report':
            p.add_argument('--a', required=True); p.add_argument('--b', required=True)
            p.add_argument('--json', action='store_true')
    args = parser.parse_args()
    path = Path(args.results)
    rows = r2._read(path)
    key = (path.parent / 'log.key').read_text().strip().encode()
    lost = lost_turns(rows, Path(args.league_log).read_text(), path.parent / 'logs', key)
    if args.command == 'lost':
        print(lost_table(lost))
    else:
        report = analyze(rows, lost, args.a, args.b)
        print(json.dumps(report, indent=2, allow_nan=False) if args.json else markdown(report), end='\n' if args.json else '')


if __name__ == '__main__':
    main()
