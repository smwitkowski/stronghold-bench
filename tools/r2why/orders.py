import os
DATA = os.environ.get('R2DATA', os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', '..', 'logs', 'r2data'))
"""Per Luna attack/move order: tick, target, n units, ordered units' median tile distance to the enemy lord at order time and +200 ticks, alive count."""
import json, gzip, glob, sys, statistics as st
R = DATA
def tile(u, v): return ((199 - u) + (599 - v)) / 2, ((599 - v) - (199 - u)) / 2
def td(a, b): return max(abs(a[0]-b[0]), abs(a[1]-b[1]))
mid = sys.argv[1]
res = [json.loads(l) for f in (f for f in ('r2-h2h', 'r2-anchors', 'r2b-h2h', 'r2b-anchors') if os.path.isdir(os.path.join(R, f))) for l in open(f'{R}/{f}/results.jsonl')]
r = next(x for x in res if x['match_id']==mid and 'reason' in x)
me = 1 if 'luna' in r['p1'] else 2; en = 3-me
tel = json.load(gzip.open(f'{R}/telemetry/{mid}.telemetry.json.gz'))
fr = {f[0]: {u[0]: u for u in f[1]} for f in tel['frames']}
ticks = sorted(fr)
def at(t): return fr[min(ticks, key=lambda x: abs(x-t))]
log = [json.loads(l) for l in open(glob.glob(f'{R}/*/logs/{mid}.jsonl')[0])]
for e in log:
    if e.get('kind')!='command' or e['player']!=me or e['cmd'] not in ('attack','move','attack_building','attack_ground','set_stance','recruit'): continue
    a = e['args']; t = e['tick']
    if e['cmd'] == 'recruit':
        print(t, 'recruit', a, e['result'].get('ok')); continue
    if e['cmd'] == 'set_stance':
        print(t, 'stance', a.get('stance'), len(a.get('unit_ids', []))); continue
    f0, f1 = at(t), at(t+200)
    lord = next(u for u in f0.values() if u[1]=='lord' and u[2]==en); lt = tile(lord[3], lord[4])
    tg = f0.get(a.get('target_id'))
    ids = a.get('unit_ids', [])
    d0 = [td(tile(f0[i][3], f0[i][4]), lt) for i in ids if i in f0]
    d1 = [td(tile(f1[i][3], f1[i][4]), lt) for i in ids if i in f1]
    tgt = (tg[1] if tg else a.get('target_id')) if e['cmd']=='attack' else {k:v for k,v in a.items() if k!='unit_ids'}
    print(t, e['cmd'], tgt, 'n', len(ids), 'alive', len(d0), '->', len(d1), 'med d', st.median(d0) if d0 else '-', '->', st.median(d1) if d1 else '-', 'min', min(d1) if d1 else '-', e['result'].get('ok'), str(e['result'].get('error') or '')[:80])
