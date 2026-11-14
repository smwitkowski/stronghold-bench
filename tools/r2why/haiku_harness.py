import os
DATA = os.environ.get('R2DATA', os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', '..', 'logs', 'r2data'))
"""Harness health per model: requests/turn, turns without end_turn, empty/no-tool replies, tool errors, truncations, orders/turn."""
import json, glob, collections, re
D = DATA + '/'
S = collections.defaultdict(collections.Counter); errs = collections.defaultdict(collections.Counter); turns_per_match = collections.defaultdict(int)
for f in glob.glob(D + 'r2-*/trace.jsonl'):
    for l in open(f):
        d = json.loads(l); m = 'haiku' if 'haiku' in d['model'] else 'luna'; s = S[m]
        turns_per_match[(d['match_id'], m)] += 1
        s['turns'] += 1
        asst = [x for x in d['exchange'] if x.get('role') == 'assistant']
        s['requests'] += len(asst)
        if len(asst) >= 8: s['hit_8_requests'] += 1
        if not asst: s['no_reply'] += 1
        names = [tc['function']['name'] for x in asst for tc in x.get('tool_calls') or []]
        if 'end_turn' not in names: s['no_end_turn'] += 1
        s['no_tool_reply'] += sum(1 for x in asst if not x.get('tool_calls'))
        s['orders'] += sum(1 for n in names if n not in ('commands','state','look','events','ascii_map','select','find_sites','building_info','report','end_turn'))
        s['reads'] += sum(1 for n in names if n in ('commands','state','look','events','ascii_map','select','find_sites','building_info','report'))
        for x in d['exchange']:
            if x.get('role') == 'tool':
                c = x.get('content') or ''
                if c.startswith('{"truncated"'): s['truncated_tool_result'] += 1
                if c.startswith('{"error"'): errs[m][re.sub(r'\d+', 'N', c[:90])] += 1
        lr = d['saw'].get('last_turn_results') or []
        s['alert_lines'] += sum(1 for r in lr if r.startswith('alert'))
for m in S:
    s = S[m]; print(m, dict(s), 'req/turn=%.2f orders/turn=%.2f' % (s['requests'] / s['turns'], s['orders'] / s['turns']))
    print('  top tool errors:', errs[m].most_common(8))
tm = collections.defaultdict(list)
for (mid, m), n in turns_per_match.items(): tm[m].append(n)
print('model turns per match', {m: (min(v), sorted(v)[len(v)//2], max(v)) for m, v in tm.items()})
