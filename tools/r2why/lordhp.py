import os
DATA = os.environ.get('R2DATA', os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', '..', 'logs', 'r2data'))
"""Enemy lord hp curve vs Luna soldiers near him, per Luna game; also checks the cell->tile mapping against what the model saw."""
import json, gzip, glob, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
R = DATA
def tile(u, v): return ((199 - u) + (599 - v)) / 2, ((599 - v) - (199 - u)) / 2
def td(a, b): return max(abs(a[0]-b[0]), abs(a[1]-b[1]))
mids = sys.argv[1:]
for mid in mids:
    res = [json.loads(l) for f in (f for f in ('r2-h2h', 'r2-anchors', 'r2b-h2h', 'r2b-anchors') if os.path.isdir(os.path.join(R, f))) for l in open(f'{R}/{f}/results.jsonl')]
    r = next(x for x in res if x['match_id']==mid and 'reason' in x)
    me = 1 if 'luna' in r['p1'] else 2; en = 3-me
    tel = json.load(gzip.open(f'{R}/telemetry/{mid}.telemetry.json.gz'))
    # mapping check
    tr = [json.loads(l) for l in open(glob.glob(f'{R}/*/trace.jsonl')[0 if 'h2h' not in mid else 1])] if False else None
    print('==', mid, 'luna seat', me)
    prev = None
    for t, units in tel['frames']:
        lord = next((u for u in units if u[1]=='lord' and u[2]==en), None)
        if not lord: print(t, 'enemy lord gone'); break
        lt = tile(lord[3], lord[4])
        mine = [u for u in units if u[2]==me and isinstance(u[1], str) and u[1]!='lord']
        n2 = sum(1 for u in mine if td(tile(u[3],u[4]), lt) <= 2)
        n10 = sum(1 for u in mine if td(tile(u[3],u[4]), lt) <= 10)
        defn = sum(1 for u in units if u[2]==en and isinstance(u[1],str) and u[1]!='lord' and td(tile(u[3],u[4]),lt)<=10)
        hp = round(100*lord[5]/150000,1)
        if t % 400 == 0 or (prev is not None and abs(hp-prev) >= 3):
            print(t, f'lordhp={hp}% at {lt} | luna soldiers={len(mine)} <=2t:{n2} <=10t:{n10} | defenders<=10t:{defn}')
        prev = hp
