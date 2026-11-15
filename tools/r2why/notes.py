import os
DATA = os.environ.get('R2DATA', os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', '..', 'logs', 'r2data'))
"""Print Luna's per-turn tick, enemy lord view, attack results and note for one match (optional tick range)."""
import json, sys
R = DATA
mid = sys.argv[1]; lo = int(sys.argv[2]) if len(sys.argv) > 2 else 0; hi = int(sys.argv[3]) if len(sys.argv) > 3 else 10**9
prefix = 'r2b' if mid.startswith('r2b-') else 'r2'
f = prefix + ('-h2h' if 'h2h' in mid else '-anchors')
for l in open(f'{R}/{f}/trace.jsonl'):
    r = json.loads(l)
    if r['match_id'] != mid or 'luna' not in r['model']: continue
    s = r['saw'].get('state', {}); t = s.get('tick', -1)
    if not lo <= t <= hi: continue
    res = [x for x in r['saw'].get('last_turn_results', []) if x.startswith(('attack', 'move'))]
    print(f"T{r['turn']} t={t} lordview={s.get('enemy_lord_in_view')} enemyunits={s.get('enemy_units_total')} my={ {k: v.get('count') for k, v in s.get('my_units', {}).items()} }")
    for x in res[:3]: print('   res:', x[:200])
    print('   note:', (r.get('note') or '')[:400])
