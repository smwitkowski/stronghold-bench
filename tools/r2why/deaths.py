import os
DATA = os.environ.get('R2DATA', os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', '..', 'logs', 'r2data'))
"""Luna soldier deaths: type, where (within 10 tiles of enemy lord / elsewhere), and what enemy stood within 3 tiles in the last frame."""
import json, gzip, collections
R = DATA
def tile(u, v): return ((199 - u) + (599 - v)) / 2, ((599 - v) - (199 - u)) / 2
def td(a, b): return max(abs(a[0]-b[0]), abs(a[1]-b[1]))
res = [json.loads(l) for f in (f for f in ('r2-h2h', 'r2-anchors', 'r2b-h2h', 'r2b-anchors') if os.path.isdir(os.path.join(R, f))) for l in open(f'{R}/{f}/results.jsonl')]
res = [r for r in res if 'reason' in r and 'luna' in r['p1'] + r['p2']]
for grp in ('h2h', 'castle2', 'rush', 'assault'):
    c = collections.Counter(); near = collections.Counter()
    for r in [x for x in res if grp in x['match_id']]:
        me = 1 if 'luna' in r['p1'] else 2; en = 3 - me
        fr = json.load(gzip.open(f"{R}/telemetry/{r['match_id']}.telemetry.json.gz"))['frames']
        for (t0, u0), (t1, u1) in zip(fr, fr[1:]):
            ids1 = {u[0] for u in u1}
            lord = next((u for u in u0 if u[1] == 'lord' and u[2] == en), None)
            for u in u0:
                if u[2] == me and isinstance(u[1], str) and u[1] != 'lord' and u[0] not in ids1:
                    p = tile(*u[3:5])
                    at = 'at enemy lord(<=10t)' if lord and td(p, tile(*lord[3:5])) <= 10 else 'elsewhere'
                    c[u[1], at] += 1
                    if at.startswith('at'):
                        for e in u0:
                            if e[2] == en and isinstance(e[1], str) and td(tile(*e[3:5]), p) <= 3: near[e[1]] += 1
    print(grp, dict(c)); print('   enemies within 3t of deaths at lord:', near.most_common(6))
