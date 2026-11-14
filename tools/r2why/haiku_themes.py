import os
DATA = os.environ.get('R2DATA', os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', '..', 'logs', 'r2data'))
"""Count model turns whose note (or assistant text) mentions themes; per model, h2h vs anchors."""
import json, glob, re, collections
D = DATA + '/'
TH = {'food': r'\bfood|bread|meat|cheese|apple', 'granary': r'granary', 'score': r'\bscore|building points', 'draw': r'\bdraw|tick cap|cap\b',
      'wall': r'\bwall', 'tower': r'tower|turret', 'gatehouse': r'gatehouse|\bgate\b', 'attack_plan': r'attack (the )?enemy|assault|rush|raid|offensiv|push (to|toward)|march', 'defend': r'defen|protect|keep lord|lord safe|safe',
      'stone': r'\bstone', 'spears_missing': r'spears? (0|needed|need)|no spears|need spears|without spears', 'gold_unchanged': r'gold.{0,20}(unused|unchanged|not (dropping|decreas))'}
cnt = collections.defaultdict(collections.Counter); turns = collections.Counter(); ex = {}
for f in glob.glob(D + 'r2-*/trace.jsonl'):
    grp = 'h2h' if 'h2h' in f else 'anch'
    for l in open(f):
        d = json.loads(l); m = 'haiku' if 'haiku' in d['model'] else 'luna'
        txt = (d['note'] or '') + ' ' + ' '.join(x.get('content') or '' for x in d['exchange'] if x.get('role') == 'assistant')
        k = (m, grp); turns[k] += 1
        for t, rx in TH.items():
            if re.search(rx, txt, re.I):
                cnt[k][t] += 1; ex.setdefault((k, t), (d['match_id'], d['turn'], d['saw']['state'].get('tick'), (d['note'] or '')[:200]))
for k in sorted(turns):
    print(k, 'turns', turns[k], {t: f"{cnt[k][t]} ({100*cnt[k][t]/turns[k]:.0f}%)" for t in TH})
for (k, t), e in sorted(ex.items()):
    if t in ('wall', 'tower', 'score', 'draw', 'granary', 'gold_unchanged'): print(k, t, e)
