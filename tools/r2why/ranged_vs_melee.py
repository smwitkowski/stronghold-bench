import os
DATA = os.environ.get('R2DATA', os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', '..', 'logs', 'r2data'))
"""All matches, all seats: after an accepted unit-attack order, how far do ranged vs melee soldiers close on the target in 200 ticks,
by starting distance? Shows whether ranged soldiers walk toward an out-of-range target at all."""
import json, gzip, glob, collections, statistics as st
R = DATA
RANGED = {'archer', 'crossbowman', 'arabian_archer', 'slinger', 'horse_archer', 'fire_thrower'}
def tile(u, v): return ((199 - u) + (599 - v)) / 2, ((599 - v) - (199 - u)) / 2
def td(a, b): return max(abs(a[0]-b[0]), abs(a[1]-b[1]))
B = [(0, 10), (10, 20), (20, 30), (30, 50), (50, 999)]
acc = collections.defaultdict(list)  # (cls, bucket, actor) -> closing distances
mv = collections.defaultdict(list)
for tf in glob.glob(f'{R}/telemetry/*.telemetry.json.gz'):
    mid = tf.split('/')[-1].replace('.telemetry.json.gz', '')
    lf = glob.glob(f'{R}/*/logs/{mid}.jsonl')
    if not lf: continue
    tel = json.load(gzip.open(tf)); meta = tel['meta']
    fr = {f[0]: {u[0]: u for u in f[1]} for f in tel['frames']}; ticks = sorted(fr)
    at = lambda t: fr[min(ticks, key=lambda x: abs(x - t))]
    for l in open(lf[0]):
        e = json.loads(l)
        if e.get('kind') != 'command' or not e['result'].get('ok') or e['cmd'] not in ('attack', 'move'): continue
        pol = meta['p%d' % e['player']]
        actor = 'luna' if 'luna' in pol else 'haiku' if 'haiku' in pol else 'bot'
        f0, f1 = at(e['tick']), at(e['tick'] + 200)
        if e['cmd'] == 'move':
            for i in e['args'].get('unit_ids', []):
                if i in f0 and i in f1:
                    c = 'ranged' if f0[i][1] in RANGED else 'melee'
                    mv[c, actor].append(td(tile(*f0[i][3:5]), tile(*f1[i][3:5])))
            continue
        tid = e['args'].get('target_id')
        if tid not in f0 or tid not in f1: continue
        tp0, tp1 = tile(*f0[tid][3:5]), tile(*f1[tid][3:5])
        for i in e['args'].get('unit_ids', []):
            if i in f0 and i in f1 and isinstance(f0[i][1], str):
                c = 'ranged' if f0[i][1] in RANGED else 'melee'
                d0 = td(tile(*f0[i][3:5]), tp0); d1 = td(tile(*f1[i][3:5]), tp1)
                b = next(x for x in B if x[0] <= d0 < x[1])
                acc[c, b, actor].append((d0 - d1, td(tile(*f0[i][3:5]), tile(*f1[i][3:5]))))
print('attack order -> per-unit: median closing on target, share that moved >=3 tiles, n')
for k in sorted(acc):
    v = acc[k]
    print(k, 'close', st.median(x[0] for x in v), 'moved>=3', round(sum(1 for x in v if x[1] >= 3) / len(v), 2), 'n', len(v))
print('move order -> median tiles moved in 200 ticks')
for k in sorted(mv): print(k, st.median(mv[k]), 'n', len(mv[k]))
