import os
DATA = os.environ.get('R2DATA', os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', '..', 'logs', 'r2data'))
"""Per-match, per-seat order breakdown from signed match logs (R2)."""
import json, glob, collections, sys
D = DATA + '/'
def short(p): return 'haiku' if 'haiku' in p else 'luna' if 'luna' in p else p
res = {}
for f in glob.glob(D + 'r2*/results.jsonl'):
    for l in open(f):
        x = json.loads(l); res[x['match_id']] = x
out = {}
for mid, x in sorted(res.items()):
    logs = glob.glob(D + f'r2*/logs/{mid}.jsonl')
    if not logs: continue
    log = logs[0]
    seats = {1: short(x['p1']), 2: short(x['p2'])}
    S = {p: dict(cmd=collections.Counter(), err=collections.Counter(), trades=[], recruit=collections.Counter(),
                 rec_err=collections.Counter(), build=collections.Counter(), build_err=collections.Counter(),
                 attack_targets=collections.Counter(), errs=collections.Counter(), inputs=0) for p in (1, 2)}
    per_slice = collections.Counter()
    for l in open(log):
        d = json.loads(l)
        if d['kind'] == 'input': S[d['player']]['inputs'] += 1; per_slice[(d['player'], d['slice'])] += 1
        if d['kind'] != 'command': continue
        s = S[d['player']]; ok = d['result'].get('ok') is True; c = d['cmd']; a = d['args']
        s['cmd'][(c, ok)] += 1
        if not ok: s['errs'][(c, str(d['result'].get('error'))[:70])] += 1
        if c == 'trade':
            r = d['result'].get('result') or {}
            s['trades'].append((d['tick'], r.get('queued') or ('sell' if a.get('qty', 0) < 0 else 'buy'), a.get('good'), a.get('qty'), r.get('gold'), ok))
        if c == 'recruit': (s['recruit'] if ok else s['rec_err'])[a.get('unit') or a.get('type') or str(a)[:30]] += a.get('count', 1) if ok else 1
        if c in ('build', 'build_wall'): (s['build'] if ok else s['build_err'])[a.get('building') or c] += 1
    for p in (1, 2):
        s = S[p]
        s['max_inputs_per_slice'] = max([v for (pp, _), v in per_slice.items() if pp == p] or [0])
        s['slices_at_12plus'] = sum(1 for (pp, _), v in per_slice.items() if pp == p and v >= 12)
    out[mid] = (x, seats, S)
if __name__ == '__main__':
    for mid, (x, seats, S) in out.items():
        print(f"\n== {mid} winner={x['winner']} {x['reason']} ticks={x['ticks']} seats={seats}")
        for p in (1, 2):
            s = S[p]; t = s['trades']
            buys = [q for q in t if q[1] == 'buy' and q[5]]; sells = [q for q in t if q[1] == 'sell' and q[5]]
            print(f" P{p} {seats[p]}: inputs={s['inputs']} max/slice={s['max_inputs_per_slice']} slices>=12={s['slices_at_12plus']}")
            print('   cmds', dict(s['cmd']))
            if t:
                print(f'   trades ok buy={len(buys)} sell={len(sells)} refused={sum(not q[5] for q in t)} buygold={sum(q[4] or 0 for q in buys)} sellgold={sum(q[4] or 0 for q in sells)}')
                g = collections.Counter(); 
                for q in buys + sells: g[(q[1], q[2])] += abs(q[3] or 0)
                print('   goods', dict(g.most_common(12)))
            print('   recruit', dict(s['recruit']), 'rec_err', dict(s['rec_err']))
            print('   build', dict(s['build']), 'err', dict(s['build_err']))
