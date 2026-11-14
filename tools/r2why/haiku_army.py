import os
DATA = os.environ.get('R2DATA', os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', '..', 'logs', 'r2data'))
"""Army over time per seat from telemetry frames: soldier counts by type, min lord hp, closest approach of soldiers to enemy keep."""
import json, gzip, sys, collections, math
D = os.path.join(DATA, 'telemetry') + '/'
for mid in sys.argv[1:]:
    t = json.load(gzip.open(D + mid + '.telemetry.json.gz')); m = t['meta']
    keeps = {b[2]: (b[3], b[4]) for b in t['buildings'][0][1] if b[1] == 'keep'}
    print('==', mid, m['p1'][4:14], 'vs', m['p2'][4:14], 'keeps', keeps)
    F = t['frames']; step = max(1, len(F) // 8)
    lordmin = {1: 150000, 2: 150000}; closest = {1: 999, 2: 999}; near_ticks = {1: 0, 2: 0}; peak = {1: 0, 2: 0}
    for tick, units in F:
        cnt = {1: 0, 2: 0}
        for uid, ty, own, u, v, hp in units:
            if own not in (1, 2): continue
            if ty == 'lord': lordmin[own] = min(lordmin[own], hp); continue
            if isinstance(ty, int): continue  # peasants/workers have numeric type ids
            cnt[own] += 1
            ek = keeps[3 - own]; d = math.hypot(u - ek[0], v - ek[1])
            closest[own] = min(closest[own], d)
        for o in (1, 2):
            peak[o] = max(peak[o], cnt[o])
            if any(own == o and not isinstance(ty, int) and ty != 'lord' and math.hypot(u - keeps[3-o][0], v - keeps[3-o][1]) < 15 for uid, ty, own, u, v, hp in units):
                near_ticks[o] += 20
    for tick, units in F[::step] + [F[-1]]:
        c = {1: collections.Counter(), 2: collections.Counter()}
        for uid, ty, own, u, v, hp in units:
            if own in (1, 2) and not isinstance(ty, int): c[own][ty] += 1
        print(f"  {tick:>6} P1 {dict(c[1])}  | P2 {dict(c[2])}")
    print(f"  lord min hp {lordmin}; soldiers' closest approach to enemy keep {dict((k, round(v)) for k, v in closest.items())}; ticks with a soldier <15 tiles of enemy keep {near_ticks}; peak soldiers {peak}")
