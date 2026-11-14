import os
DATA = os.environ.get('R2DATA', os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', '..', 'logs', 'r2data'))
"""Dump notes (and optional text content) per model turn: python3 notes.py <match_id> <player> [regex]"""
import json, glob, re, sys
D = DATA + '/'
mid, pl = sys.argv[1], int(sys.argv[2]); rx = re.compile(sys.argv[3], re.I) if len(sys.argv) > 3 else None
for f in glob.glob(D + 'r2-*/trace.jsonl'):
    for l in open(f):
        d = json.loads(l)
        if d['match_id'] != mid or d['player'] != pl: continue
        txt = d['note'] or ''
        if rx and not rx.search(txt): continue
        print(f"t{d['turn']} tick{d['saw']['state'].get('tick')}: {txt[:400]}")
