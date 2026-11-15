import os
DATA = os.environ.get('R2DATA', os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', '..', 'logs', 'r2data'))
"""Luna's accepted attack-on-lord orders: share of ordered soldiers that were ranged AND beyond ~28 tiles of the lord
(they stand still: see ranged_vs_melee.py), per game and overall."""
import json, gzip, glob
R = DATA
RANGED = {'archer', 'crossbowman', 'arabian_archer', 'slinger', 'horse_archer', 'fire_thrower'}
def tile(u, v): return ((199 - u) + (599 - v)) / 2, ((599 - v) - (199 - u)) / 2
def td(a, b): return max(abs(a[0]-b[0]), abs(a[1]-b[1]))
res = [json.loads(l) for f in (f for f in ('r2-h2h', 'r2-anchors', 'r2b-h2h', 'r2b-anchors') if os.path.isdir(os.path.join(R, f))) for l in open(f'{R}/{f}/results.jsonl')]
res = [r for r in res if 'reason' in r and 'luna' in r['p1'] + r['p2']]
T = [0, 0, 0, 0]
for r in res:
    mid = r['match_id']; me = 1 if 'luna' in r['p1'] else 2; en = 3 - me
    fr = {f[0]: {u[0]: u for u in f[1]} for f in json.load(gzip.open(f'{R}/telemetry/{mid}.telemetry.json.gz'))['frames']}
    ticks = sorted(fr)
    n = slots = dead = orders_all_dead = 0
    for l in open(glob.glob(f'{R}/*/logs/{mid}.jsonl')[0]):
        e = json.loads(l)
        if e.get('kind') != 'command' or e['player'] != me or e['cmd'] != 'attack' or not e['result'].get('ok'): continue
        f = fr[min(ticks, key=lambda x: abs(x - e['tick']))]
        t = f.get(e['args']['target_id'])
        if not t or t[1] != 'lord': continue
        n += 1; lt = tile(*t[3:5]); ds = 0
        for i in e['args']['unit_ids']:
            if i in f:
                slots += 1
                if f[i][1] in RANGED and td(tile(*f[i][3:5]), lt) > 28: dead += 1; ds += 1
        if ds and ds == sum(1 for i in e['args']['unit_ids'] if i in f): orders_all_dead += 1
    if n:
        print(mid, f'lord orders {n}, unit-slots {slots}, ranged&>28t {dead} ({round(100*dead/max(1,slots))}%), orders where every unit is ranged&>28t: {orders_all_dead}')
    T = [T[0] + n, T[1] + slots, T[2] + dead, T[3] + orders_all_dead]
print('TOTAL lord orders', T[0], 'slots', T[1], 'dead slots', T[2], f'({round(100*T[2]/T[1])}%)', 'all-dead orders', T[3])
