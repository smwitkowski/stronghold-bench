import os
DATA = os.environ.get('R2DATA', os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', '..', 'logs', 'r2data'))
"""Did food buys deliver? Per LLM seat: food buys accepted, granary built?, max food stock, gold change across buy slices."""
import json, gzip, glob, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from haiku_orders import out
D = os.path.join(DATA, 'telemetry') + '/'
FOOD = ('bread', 'meat', 'cheese', 'apples')
tot = {}
for mid, (x, seats, S) in out.items():
    t = json.load(gzip.open(D + mid + '.telemetry.json.gz'))
    for p in (1, 2):
        m = seats[p]
        if m not in ('haiku', 'luna'): continue
        s = S[p]
        fb = [q for q in s['trades'] if q[1] == 'buy' and q[2] in FOOD and q[5]]
        ob = [q for q in s['trades'] if q[1] == 'buy' and q[2] not in FOOD and q[5]]
        gran = s['build'].get('granary', 0)
        maxfood = max(sum(e[str(p)]['stock'].get(f, 0) for f in FOOD) for _, e in t['economy'])
        g0 = t['economy'][0][1][str(p)]['gold']; g1 = t['economy'][-1][1][str(p)]['gold']
        print(f"{mid:40} P{p} {m:6} foodbuys={len(fb):4} quoted={-sum(q[4] or 0 for q in fb):7} otherbuys={len(ob):3} granary={gran} maxfood={maxfood:4} gold {g0}->{g1}")
        a = tot.setdefault(m, [0, 0, 0, 0]); a[0] += 1; a[1] += len(fb); a[2] += (gran > 0); a[3] += (maxfood > 0)
print('totals [seats, foodbuys, seats_with_granary, seats_with_any_food]', tot)
