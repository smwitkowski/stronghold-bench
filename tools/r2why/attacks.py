import os
DATA = os.environ.get('R2DATA', os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', '..', 'logs', 'r2data'))
"""Per Luna game: what attack orders target, army make-up, how close soldiers get to the enemy lord, lord hp."""
import json, gzip, glob, collections, math, sys
R = DATA
RANGED = {'archer', 'crossbowman', 'arabian_archer', 'slinger', 'horse_archer', 'fire_thrower'}

def tile(u, v):  # cell -> tile, derived from lord cell/tile pairs: u=199-(x-y), v=599-(x+y)
    return ((199 - u) + (599 - v)) / 2, ((599 - v) - (199 - u)) / 2

def tdist(a, b):
    ax, ay = tile(*a); bx, by = tile(*b)
    return max(abs(ax - bx), abs(ay - by))

res = [json.loads(l) for f in (f for f in ('r2-h2h', 'r2-anchors', 'r2b-h2h', 'r2b-anchors') if os.path.isdir(os.path.join(R, f))) for l in open(f'{R}/{f}/results.jsonl')]
res = [r for r in res if 'reason' in r and 'luna' in (r['p1'] + r['p2'])]
out = {}
for r in res:
    mid = r['match_id']; me = 1 if 'luna' in r['p1'] else 2; en = 3 - me
    tel = json.load(gzip.open(f'{R}/telemetry/{mid}.telemetry.json.gz'))
    frames = tel['frames']
    log = [json.loads(l) for l in open(glob.glob(f'{R}/*/logs/{mid}.jsonl')[0])]
    def frame_at(t):
        return min(frames, key=lambda f: abs(f[0] - t))
    bld_ids = {b[0]: b[1] for _, bl in tel['buildings'] for b in bl}
    tgt = collections.Counter(); sizes = []; utypes = collections.Counter(); cmds = collections.Counter()
    lordorders = []
    for e in log:
        if e.get('kind') != 'command' or e['player'] != me: continue
        cmds[e['cmd'], e['result'].get('ok')] += 1
        if e['cmd'] != 'attack' or not e['result'].get('ok'): continue
        f = {u[0]: u for u in frame_at(e['tick'])[1]}
        t = f.get(e['args']['target_id'])
        tt = 'lord' if t and t[1] == 'lord' else ('unit:' + str(t[1]) if t else 'gone?')
        tgt[tt] += 1
        ids = e['args'].get('unit_ids', [])
        sizes.append(len(ids))
        for i in ids:
            if i in f: utypes[f[i][1]] += 1
        if tt == 'lord': lordorders.append(e['tick'])
    # proximity to enemy lord, lord hp
    near = collections.Counter(); minhp = 150000; closest = []; peak = collections.Counter(); enemy_near_keep = []
    soldier_seen = {}
    for t, units in frames:
        lord = next((u for u in units if u[1] == 'lord' and u[2] == en), None)
        if not lord: continue
        minhp = min(minhp, lord[5])
        mine = [u for u in units if u[2] == me and isinstance(u[1], str) and u[1] != 'lord']
        d = [tdist((u[3], u[4]), (lord[3], lord[4])) for u in mine]
        for k in (2, 5, 10, 20):
            if any(x <= k for x in d): near[k] += 1
        closest.append(min(d) if d else 999)
        c = collections.Counter(u[1] for u in mine)
        if sum(c.values()) > sum(peak.values()): peak = c
        # enemy soldiers within 10 tiles of their own lord
        enemy_near_keep.append(sum(1 for u in units if u[2] == en and isinstance(u[1], str) and u[1] != 'lord'
                                   and tdist((u[3], u[4]), (lord[3], lord[4])) <= 10))
        for u in mine: soldier_seen.setdefault(u[0], u[1])
    tot = collections.Counter(soldier_seen.values())
    out[mid] = dict(seat=me, winner=r['winner'], reason=r['reason'], ticks=r['ticks'],
                    attack_ok=sum(tgt.values()), targets=dict(tgt), first_lord_order=lordorders[:1],
                    mean_units=round(sum(sizes) / max(1, len(sizes)), 1), attacker_types=dict(utypes),
                    soldiers_ever=dict(tot), peak_army=dict(peak),
                    frames_within={k: near[k] * 20 for k in near}, closest_tiles=min(closest) if closest else None,
                    enemy_lord_min_hp_pct=round(100 * minhp / 150000, 1),
                    enemy_def_near_lord_median=sorted(enemy_near_keep)[len(enemy_near_keep) // 2] if enemy_near_keep else None,
                    cmds={f'{k[0]}:{k[1]}': v for k, v in cmds.items() if k[0] in ('attack', 'move', 'attack_building', 'attack_ground', 'attack_wall', 'recruit', 'set_stance', 'build_siege')})
for k, v in out.items():
    print(k, json.dumps(v))
json.dump(out, open(sys.argv[1] if len(sys.argv) > 1 else '/dev/null', 'w'), indent=1)
