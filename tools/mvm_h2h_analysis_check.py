"""Offline checks for general head-to-head analysis."""
import hashlib
import hmac
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

import mvm_h2h_analysis as h

ROOT = Path(__file__).resolve().parents[1]

class H2HTest(unittest.TestCase):
    def test_analysis_and_cli(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d); (root / 'logs').mkdir()
            rows = []
            key = b'synthetic-key'
            (root / 'log.key').write_text(key.decode())
            for seed in (1, 2):
                for seat in (1, 2):
                    mid = f'cdx-h2h-s{seed}-{seat}-p1'
                    row = dict(match_id=mid, unit_id=f'cdx-h2h-s{seed}', seed=seed,
                               p1='A' if seat == 1 else 'B', p2='B' if seat == 1 else 'A',
                               winner=seat, reason='lord dead', ticks=5000)
                    rows.append(row)
                    entries = [dict(kind='mvm_start', input_history_complete=True)]
                    entries += [dict(kind='input', cmd='end_turn', player=p) for p in (1, 2) for _ in range(20)]
                    previous = ''
                    for seq, entry in enumerate(entries):
                        entry.update(seq=seq, prev=previous)
                        entry['mac'] = hmac.new(key, json.dumps(entry, sort_keys=True).encode(), hashlib.sha256).hexdigest()
                        previous = entry['mac']
                    (root / 'logs' / (mid + '.jsonl')).write_text(''.join(json.dumps(e)+'\n' for e in entries))
            (root / 'results.jsonl').write_text(''.join(json.dumps(x)+'\n' for x in rows))
            # 5% remains included, 10% excludes the whole game and its pair.
            text = 'cdx-h2h-s1-1-p1 player 1 turn 1 LOST TURN: HTTP 500\n'
            text += 'cdx-h2h-s2-1-p1 player 2 turn 1 LOST TURN: HTTP 500\ncdx-h2h-s2-1-p1 player 2 turn 2 LOST TURN: HTTP 500\n'
            (root / 'league.log').write_text(text)
            lost = h.lost_turns(rows, text, root / 'logs', key)
            self.assertFalse(lost[0]['excluded']); self.assertTrue(lost[5]['excluded'])
            report = h.analyze(rows, lost, 'A', 'B')
            self.assertEqual(report['primary']['complete_pairs'], 1)
            self.assertEqual(report['primary']['mean'], 2)
            self.assertEqual(report['outcomes']['games'], 3)
            self.assertEqual(report['ratings']['players']['B']['rating'], 1000)
            cmd = [sys.executable, str(ROOT/'tools/mvm_h2h_analysis.py'), 'report', '--results', str(root/'results.jsonl'), '--league-log', str(root/'league.log'), '--a', 'A', '--b', 'B', '--json']
            parsed = json.loads(subprocess.check_output(cmd, text=True))
            self.assertEqual(parsed['primary']['mean'], 2)
            self.assertIn('10.00%', subprocess.check_output(cmd[:2]+['lost']+cmd[3:7], text=True))
            empty = h.analyze(rows, [dict(x, excluded=True) for x in lost], 'A', 'B')
            self.assertIsNone(empty['ratings'])
            self.assertIn('No eligible games', h.markdown(empty))
            with self.assertRaises(ValueError):
                h.lost_turns(rows, text, root / 'logs', b'wrong-key')
            print('SAMPLE lost share=10.00% excluded=yes; complete_pairs=1 mean=2.0')

    def test_r2_output_byte_identical(self):
        output = subprocess.check_output([sys.executable, str(ROOT/'tools/mvm_r2_analysis.py'), 'report', '--h2h', '/dev/null', '--anchors', '/dev/null'])
        self.assertEqual(hashlib.sha256(output).hexdigest(), '2bc75750bd497421e436401812a8993457f719618e66747d2374e82dd0560050')

if __name__ == '__main__':
    unittest.main()
