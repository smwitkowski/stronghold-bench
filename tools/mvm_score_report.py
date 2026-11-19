#!/usr/bin/env python3
"""Report score-rule counterfactuals for tick-cap games."""
import argparse
from collections import defaultdict
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'bridge'))
from mvm_result_engine import decide


def read_jsonl(path):
    return [json.loads(line) for line in Path(path).read_text().splitlines() if line.strip()]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--replays', required=True)
    parser.add_argument('--cap-dir', required=True)
    parser.add_argument('--results', required=True)
    parser.add_argument('--out-dir', required=True)
    parser.add_argument('--allow-missing', action='store_true')
    args = parser.parse_args()
    replay_scores = {}
    for line in Path(args.replays).read_text().splitlines():
        if not line.startswith('SCORE '):
            continue
        _, match, payload = line.split(' ', 2)
        if match in replay_scores:
            raise ValueError(f'duplicate SCORE for {match}')
        replay_scores[match] = json.loads(payload)
    lord_rows = read_jsonl(Path(args.cap_dir) / 'tiebreak-lord_health.jsonl')
    lord_winners = {}
    for row in lord_rows:
        match = row['match_id']
        if match in lord_winners:
            raise ValueError(f'duplicate lord_health result for {match}')
        lord_winners[match] = row['winner']
    rows = read_jsonl(args.results)
    stats = defaultdict(lambda: [0, 0, 0])
    scored = missing = agree = decided = castle_wins = castle_sides = 0
    output = []
    for row in rows:
        if row.get('reason') != 'tick cap':
            output.append(row)
            continue
        match = row['match_id']
        if match not in replay_scores:
            print(f'GAME {match} MISSING')
            missing += 1
            output.append(row)
            continue
        if match not in lord_winners:
            raise ValueError(f'missing lord_health result for {match}')
        scores = replay_scores[match]
        s1, s2 = scores['1'], scores['2']
        cap = row['ticks']
        winner = decide(alive={1: True, 2: True}, tick=cap, cap=cap,
                        scores={1: s1['score'], 2: s2['score']}, draw_at_cap=False)['winner']
        lord = lord_winners[match]
        same = winner == lord
        if lord is not None:
            decided += 1
            agree += same
        scored += 1
        print(f"GAME {match} p1={row['p1']} p2={row['p2']} score1={s1['score']} game_score1={s1['game_score']} score2={s2['score']} game_score2={s2['game_score']} winner={winner} lord_health={lord} agree={'Y' if same else 'N'}")
        for side in (1, 2):
            policy = row[f'p{side}']
            stats[policy][1 if winner is None else 0 if winner == side else 2] += 1
            if policy == 'castle2' and not row[f'p{3-side}'].startswith('llm:'):
                castle_sides += 1
                castle_wins += winner == side
        output.append(dict(row, winner=winner, reason='tick cap tiebreak score'))
    out = Path(args.out_dir)
    out.mkdir(parents=True, exist_ok=True)
    (out / 'tiebreak-score.jsonl').write_text(''.join(json.dumps(row, separators=(',', ':')) + '\n' for row in output))
    print(f'SCORE-GAMES {scored} MISSING {missing}')
    print(f'AGREE-LORD-DECIDED {agree}/{decided}')
    print(f'CASTLE2-STANDOFFS-SIDES-CASTLE2 {castle_wins}/{castle_sides}')
    for policy, counts in sorted(stats.items()):
        print(f'RULE score {policy} W-D-L {counts[0]}-{counts[1]}-{counts[2]}')
    return 1 if missing and not args.allow_missing else 0


if __name__ == '__main__':
    sys.exit(main())
