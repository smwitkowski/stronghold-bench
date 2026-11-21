#!/usr/bin/env python3
"""Report tick-cap counterfactuals from recorded telemetry.

Distance uses a Euclidean screen-grid proxy (delta u / 2, delta v), not exact map or path distance.
"""
import argparse
import gzip
import json
import math
from collections import defaultdict
from pathlib import Path

RULES = ("lord_health", "military_hp", "gold", "buildings", "lexicographic")


def leader(a, b, band=0.05, mode="relative"):
    if mode not in ("relative", "absolute"):
        raise ValueError(f"unknown band mode: {mode}")
    if abs(a-b) <= band * (max(abs(a), abs(b)) if mode == "relative" else 1):
        return None
    return 1 if a > b else 2


def series(data, key):
    rows = data[key]
    if not isinstance(rows, list) or not rows:
        raise ValueError(f"{key} must be a nonempty series")
    previous = -math.inf
    for row in rows:
        if not isinstance(row, list) or len(row) != 2:
            raise ValueError(f"invalid {key} series")
        tick = number(row[0])
        if tick < 0 or tick < previous:
            raise ValueError(f"invalid {key} tick")
        previous = tick
    return rows


def number(x):
    if isinstance(x, bool) or not isinstance(x, (int, float)) or not math.isfinite(x):
        raise ValueError(f"invalid number: {x!r}")
    return x


def analyze_telemetry(data):
    frames = series(data, 'frames')
    econ = series(data, 'economy')
    buildings = series(data, 'buildings')
    hp = series(data, 'building_hp')
    for _, state in econ:
        if not isinstance(state, dict): raise ValueError('invalid economy')
        for side in ('1', '2'):
            if not isinstance(state.get(side), dict): raise ValueError('invalid economy side')
            number(state[side]['gold'])
    for _, rows in buildings:
        if not isinstance(rows, list): raise ValueError('invalid buildings')
        for item in rows:
            if not isinstance(item, list) or len(item) != 6: raise ValueError('invalid building row')
            bid, typ, owner, cx, cy, tiles = item
            number(bid); number(owner); number(cx); number(cy)
            if not isinstance(typ, str) or not isinstance(tiles, list): raise ValueError('invalid building type or tiles')
            for run in tiles:
                if not isinstance(run, list) or len(run) != 3: raise ValueError('invalid footprint')
                for n in run: number(n)
    initial = {}
    parsed = []
    for tick, units in frames:
        if not isinstance(units, list): raise ValueError('invalid units')
        sides = {1: {'lords': [], 'military': []}, 2: {'lords': [], 'military': []}}
        for unit in units:
            if not isinstance(unit, list) or len(unit) != 6: raise ValueError('invalid unit')
            uid, typ, owner, x, y, health = unit
            if not isinstance(typ, (str, int)) or isinstance(typ, bool): raise ValueError('invalid unit type')
            number(uid); number(owner); number(x); number(y); number(health)
            if owner not in (1, 2): continue
            if isinstance(typ, str):
                if typ.lower() == 'lord':
                    initial.setdefault((owner, uid), health)
                    sides[owner]['lords'].append(unit)
                else:
                    sides[owner]['military'].append(unit)
        for side in (1, 2):
            if len(sides[side]['lords']) > 1: raise ValueError('multiple lords for side')
        parsed.append((tick, sides))
    for side in (1, 2):
        ids = [key for key in initial if key[0] == side]
        if len(ids) != 1 or initial[ids[0]] <= 0: raise ValueError('missing or ambiguous initial lord')
    def values(sides, side):
        lord = sides[side]['lords']
        lhp = lord[0][5] / initial[(side, lord[0][0])] if lord else 0
        military = sides[side]['military']
        return lhp, len(military), sum(u[5] for u in military)
    last_tick, last = parsed[-1]
    boundary = max(0, last_tick - 4800)
    window = [(t, s) for t, s in parsed if t >= boundary]
    if not window: raise ValueError('inadequate frame trend baseline')
    start = window[0][1]
    def gold(row, side):
        return number(row[1][str(side)]['gold'])
    start_econ = [row for row in econ if row[0] >= boundary]
    if not start_econ: raise ValueError('no economy trend baseline')
    final_gold = {s: gold(econ[-1], s) for s in (1, 2)}
    latest_hp = {}
    for tick, rows in hp:
        if not isinstance(rows, list): raise ValueError('invalid building hp')
        for item in rows:
            if not isinstance(item, list) or len(item) != 3: raise ValueError('invalid building hp row')
            bid, cur, maximum = item
            number(bid)
            latest_hp[bid] = (number(cur), number(maximum))
    counts = {1: 0, 2: 0}
    for item in buildings[-1][1]:
        if not isinstance(item, list) or len(item) != 6: raise ValueError('invalid building row')
        bid, typ, owner, cx, cy, tiles = item
        if not isinstance(typ, str) or not isinstance(tiles, list): raise ValueError('invalid building type or tiles')
        if owner not in (1, 2) or 'wall' in typ.lower(): continue
        if bid not in latest_hp: raise ValueError(f'missing building hp for {bid}')
        cur, maximum = latest_hp[bid]
        if not (cur == 0 and maximum > 0): counts[owner] += 1
    result = {}
    for side in (1, 2):
        lh, count, mh = values(last, side)
        slh, _, smh = values(start, side)
        threatened = False
        for _, sides in window:
            if sides[side]['lords']:
                lord = sides[side]['lords'][0]
                threatened |= any(math.hypot((u[3]-lord[3])/2, u[4]-lord[4]) <= 20 for u in sides[3-side]['military'])
        result[side] = {'lord_health': lh, 'military_count': count, 'military_hp': mh,
                        'gold': final_gold[side], 'buildings': counts[side],
                        'lord_hp_lost': slh-lh, 'military_hp_change': mh-smh,
                        'gold_change': final_gold[side]-gold(start_econ[0], side),
                        'enemy_near_lord': threatened,
                        'lord_lost_health': any(values(window[i][1], side)[0] < values(window[i-1][1], side)[0] for i in range(1, len(window)))}
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--results', action='append', required=True)
    parser.add_argument('--telemetry', action='append', required=True)
    parser.add_argument('--out-dir', default='cap-counterfactuals')
    parser.add_argument('--band', type=float, default=0.05)
    parser.add_argument('--band-mode', choices=('relative', 'absolute'), default='relative')
    args = parser.parse_args()
    if not math.isfinite(args.band) or not 0 <= args.band < 1: parser.error('--band must be in [0, 1)')
    index = defaultdict(list)
    for directory in args.telemetry:
        root = Path(directory)
        if not root.is_dir(): raise ValueError(f'not a telemetry directory: {root}')
        for path in root.rglob('*.json*'):
            if path.name.endswith(('.json', '.json.gz')):
                name = path.name.removesuffix('.gz').removesuffix('.json').removesuffix('.telemetry')
                index[name].append(path)
    sources = [Path(p) for p in args.results]
    output = Path(args.out_dir)
    output.mkdir(parents=True, exist_ok=True)
    stats = {rule: defaultdict(lambda: [0, 0, 0]) for rule in RULES}
    total = 0
    loss_total = 0
    combined = {rule: [] for rule in RULES}
    print(f'BAND MODE {args.band_mode} (lord health; other rules relative)')
    print('Military includes every named unit except lord, including engineer.')
    print('Distance: Euclidean screen-grid proxy (u/2,v), not exact map distance; threshold 20; trend window: last 4800 ticks.')
    for source in sources:
        print(f'SOURCE {source}')
        rows = [json.loads(line) for line in source.read_text().splitlines() if line.strip()]
        outputs = {rule: [] for rule in RULES}
        source_loss = 0
        for row in rows:
            if row.get('reason') != 'tick cap':
                for rule in RULES: outputs[rule].append(row)
                continue
            match = row['match_id']
            paths = index[match]
            if len(paths) != 1: raise ValueError(f'{match}: expected one telemetry file, found {len(paths)}')
            with (gzip.open(paths[0], 'rt') if paths[0].suffix == '.gz' else paths[0].open()) as f:
                data = json.load(f)
            if 'meta' not in data or not isinstance(data['meta'], dict): raise ValueError('missing telemetry meta')
            for key in ('match_id', 'p1', 'p2', 'ticks', 'reason'):
                if key in data['meta'] and (key not in row or data['meta'][key] != row[key]):
                    raise ValueError(f'telemetry {key} mismatch')
            measures = analyze_telemetry(data)
            leaders = {r: leader(measures[1][r], measures[2][r], args.band) for r in ('lord_health', 'military_count', 'military_hp', 'gold', 'buildings', 'lord_hp_lost', 'military_hp_change', 'gold_change')}
            leaders['lord_health'] = leader(measures[1]['lord_health'], measures[2]['lord_health'], args.band, args.band_mode)
            leaders['lexicographic'] = leaders['lord_health'] or leaders['military_hp']
            total += 1
            lost = any(measures[side]['lord_lost_health'] for side in (1, 2))
            source_loss += lost
            loss_total += lost
            print(f"GAME {match} p1={row['p1']} p2={row['p2']} side1={json.dumps(measures[1], sort_keys=True, separators=(',', ':'))} side2={json.dumps(measures[2], sort_keys=True, separators=(',', ':'))} leaders={json.dumps({r: value or '=' for r, value in leaders.items()}, separators=(',', ':'))}")
            for rule in RULES:
                winner = leaders[rule]
                outputs[rule].append(dict(row, winner=winner, reason=f'tick cap tiebreak {rule}'))
                for side in (1, 2):
                    stats[rule][row[f'p{side}']][1 if winner is None else 0 if winner == side else 2] += 1
        source_caps = sum(row.get('reason') == 'tick cap' for row in rows)
        print(f'SOURCE CAP-GAMES {source_caps}')
        print(f'SOURCE LORD-LOSS {source_loss}/{source_caps} cap games had a lord losing health')
        for rule in RULES:
            combined[rule].extend(outputs[rule])
            source_stats = defaultdict(lambda: [0, 0, 0])
            for original, changed in zip(rows, outputs[rule]):
                if original.get('reason') != 'tick cap':
                    continue
                for side in (1, 2):
                    winner = changed['winner']
                    source_stats[original[f'p{side}']][1 if winner is None else 0 if winner == side else 2] += 1
            for policy, counts in sorted(source_stats.items()):
                print(f'SOURCE RULE {rule} {policy} W-D-L {counts[0]}-{counts[1]}-{counts[2]}')
    for rule in RULES:
        dest = output / f'tiebreak-{rule}.jsonl'
        dest.write_text(''.join(json.dumps(row, separators=(',', ':'))+'\n' for row in combined[rule]))
        print(f'OUTPUT {rule} {dest}')
    print(f'CAP-GAMES {total}')
    print(f'LORD-LOSS {loss_total}/{total} cap games had a lord losing health')
    for rule in RULES:
        for policy, counts in sorted(stats[rule].items()): print(f'RULE {rule} {policy} W-D-L {counts[0]}-{counts[1]}-{counts[2]}')


if __name__ == '__main__':
    main()
