import os
DATA = os.environ.get('R2DATA', os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', '..', 'logs', 'r2data'))
"""Defender lord hp/position and attacker soldiers' distance to it over time: python3 lordsiege.py <match> <defender_player>"""
import json, gzip, sys, math, collections
D = os.path.join(DATA, 'telemetry') + '/'
mid, dp = sys.argv[1], int(sys.argv[2]); ap = 3 - dp
t = json.load(gzip.open(D + mid + '.telemetry.json.gz'))
for tick, units in t['frames'][::int(sys.argv[3]) if len(sys.argv) > 3 else 25]:
    lord = [u for u in units if u[1] == 'lord' and u[2] == dp]
    if not lord: print(tick, 'lord gone'); continue
    _, _, _, lu, lv, hp = lord[0]
    ds = sorted(math.hypot(u[3] - lu, u[4] - lv) for u in units if u[2] == ap and not isinstance(u[1], int) and u[1] != 'lord')
    de = collections.Counter(u[1] for u in units if u[2] == dp and not isinstance(u[1], int) and u[1] != 'lord')
    print(f"{tick:>6} lord hp={hp:>6} at=({lu},{lv}) attackers={len(ds)} within8={sum(d < 8 for d in ds)} within20={sum(d < 20 for d in ds)} nearest={ds[0] if ds else None:.0f}  defenders={dict(de)}" if ds else f"{tick} hp={hp} no attackers")
