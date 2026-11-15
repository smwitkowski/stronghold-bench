import os
DATA = os.environ.get('R2DATA', os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', '..', 'logs', 'r2data'))
"""For each frame where the enemy lord loses hp in a Luna game: nearest Luna melee and ranged soldier (tiles), and
the share of damage dealt while a Luna melee soldier was within 2 tiles. Also hp lost per game."""
import json, gzip, glob, collections
R = DATA
RANGED = {'archer', 'crossbowman', 'arabian_archer', 'slinger', 'horse_archer', 'fire_thrower'}
def tile(u, v): return ((199 - u) + (599 - v)) / 2, ((599 - v) - (199 - u)) / 2
def td(a, b): return max(abs(a[0]-b[0]), abs(a[1]-b[1]))
res = [json.loads(l) for f in (f for f in ('r2-h2h', 'r2-anchors', 'r2b-h2h', 'r2b-anchors') if os.path.isdir(os.path.join(R, f))) for l in open(f'{R}/{f}/results.jsonl')]
res = [r for r in res if 'reason' in r and 'luna' in r['p1'] + r['p2']]
rng_hist = collections.Counter()
for r in res:
    mid = r['match_id']; me = 1 if 'luna' in r['p1'] else 2; en = 3 - me
    fr = json.load(gzip.open(f'{R}/telemetry/{mid}.telemetry.json.gz'))['frames']
    prev = None; tot = melee_dmg = ranged_only = other = 0; ranged_d = []
    for t, units in fr:
        lord = next((u for u in units if u[1] == 'lord' and u[2] == en), None)
        if not lord: break
        if prev is not None and lord[5] < prev:
            d = prev - lord[5]; tot += d; lt = tile(*lord[3:5])
            mine = [u for u in units if u[2] == me and isinstance(u[1], str) and u[1] != 'lord']
            dm = min([td(tile(*u[3:5]), lt) for u in mine if u[1] not in RANGED] or [999])
            dr = min([td(tile(*u[3:5]), lt) for u in mine if u[1] in RANGED] or [999])
            if dm <= 2: melee_dmg += d
            elif dr < 999 and dr <= 30: ranged_only += d; ranged_d.append(dr); rng_hist[int(dr // 5) * 5] += 1
            else: other += d
        prev = lord[5]
    if tot:
        print(mid, f'lord lost {round(100*tot/150000,1)}%: melee<=2t {round(100*melee_dmg/150000,1)}%, ranged-only {round(100*ranged_only/150000,1)}% (nearest ranged median {sorted(ranged_d)[len(ranged_d)//2] if ranged_d else "-"}t, max {max(ranged_d) if ranged_d else "-"}), other {round(100*other/150000,1)}%')
    else:
        print(mid, 'lord never hit')
print('nearest-ranged distance (5-tile bins) on ranged-only damage frames:', sorted(rng_hist.items()))
