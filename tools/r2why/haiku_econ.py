import os
DATA = os.environ.get('R2DATA', os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', '..', 'logs', 'r2data'))
"""Gold/popularity/pop/food stock trajectory per seat from telemetry economy."""
import json, gzip, sys
D = os.path.join(DATA, 'telemetry') + '/'
FOOD = ('bread', 'meat', 'cheese', 'apples')
for mid in sys.argv[1:]:
    t = json.load(gzip.open(D + mid + '.telemetry.json.gz'))
    print('==', mid, t['meta']['p1'][4:], 'vs', t['meta']['p2'][4:])
    E = t['economy']; step = max(1, len(E) // 14)
    for tick, e in E[::step] + [E[-1]]:
        row = []
        for p in ('1', '2'):
            s = e[p]; st = s['stock']
            row.append(f"P{p} g={s['gold']:>6} pop%={s['popularity']:>5} popn={s['population']:>3}/{s['housing']:>3} tax={s['tax']:>2} food={sum(st.get(f,0) for f in FOOD):>4} wood={st.get('wood',0):>3} stone={st.get('stone',0):>3}")
        print(f"{tick:>6} | " + ' | '.join(row))
