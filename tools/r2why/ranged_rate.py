import os
DATA = os.environ.get('R2DATA', os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', '..', 'logs', 'r2data'))
"""Enemy-lord hp lost per 1000 ticks while >=10 Luna ranged soldiers are within 25 tiles and no Luna melee within 2 (pooled)."""
import json, gzip
R = DATA
RANGED = {'archer', 'crossbowman', 'arabian_archer', 'slinger', 'horse_archer', 'fire_thrower'}
def tile(u, v): return ((199 - u) + (599 - v)) / 2, ((599 - v) - (199 - u)) / 2
def td(a, b): return max(abs(a[0]-b[0]), abs(a[1]-b[1]))
res = [json.loads(l) for f in (f for f in ('r2-h2h', 'r2-anchors', 'r2b-h2h', 'r2b-anchors') if os.path.isdir(os.path.join(R, f))) for l in open(f'{R}/{f}/results.jsonl')]
res = [r for r in res if 'reason' in r and 'luna' in r['p1'] + r['p2']]
ticks = lost = 0; mel_t = mel_l = 0
for r in res:
    me = 1 if 'luna' in r['p1'] else 2; en = 3 - me
    fr = json.load(gzip.open(f"{R}/telemetry/{r['match_id']}.telemetry.json.gz"))['frames']
    for (t0, u0), (t1, u1) in zip(fr, fr[1:]):
        l0 = next((u for u in u0 if u[1] == 'lord' and u[2] == en), None); l1 = next((u for u in u1 if u[1] == 'lord' and u[2] == en), None)
        if not l0 or not l1: continue
        lt = tile(*l0[3:5]); mine = [u for u in u0 if u[2] == me and isinstance(u[1], str) and u[1] != 'lord']
        nr = sum(1 for u in mine if u[1] in RANGED and td(tile(*u[3:5]), lt) <= 25)
        nm = sum(1 for u in mine if u[1] not in RANGED and td(tile(*u[3:5]), lt) <= 2)
        if nr >= 10 and nm == 0: ticks += t1 - t0; lost += max(0, l0[5] - l1[5])
        if nm >= 5: mel_t += t1 - t0; mel_l += max(0, l0[5] - l1[5])
print(f'ranged-only (>=10 within 25t): {ticks} ticks, {round(100*lost/150000,1)}% lost -> {round(100*lost/150000/ticks*1000,2)}%/1000 ticks')
print(f'melee (>=5 within 2t): {mel_t} ticks, {round(100*mel_l/150000,1)}% lost -> {round(100*mel_l/150000/mel_t*1000,2)}%/1000 ticks')
