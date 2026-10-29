"""Summarize Harbor trials of the real task: per trial reward, raw, validity and the signed command log;
then n, mean and 95% CI (Student t) of the reward and of raw food/month.
  python3 tools/jobs_report.py /root/jobs/g2-pilot [more job dirs ...]"""
import glob
import json
import math
import statistics
import sys
from collections import Counter
from pathlib import Path

T975 = {1: 12.706, 2: 4.303, 3: 3.182, 4: 2.776, 5: 2.571, 6: 2.447, 7: 2.365, 8: 2.306, 9: 2.262, 10: 2.228}


def ci(xs):
    m = statistics.mean(xs)
    if len(xs) < 2:
        return m, float("nan")
    return m, T975.get(len(xs) - 1, 1.96) * statistics.stdev(xs) / math.sqrt(len(xs))


trials = []
for root in sys.argv[1:]:
    for rj in sorted(glob.glob(f"{root}/*/*/result.json")):
        t = Path(rj).parent
        res = json.loads(Path(rj).read_text())
        rw = t / "verifier/reward.json"
        r = json.loads(rw.read_text()) if rw.exists() else {}
        log = t / "artifacts/var/lib/bench/log.jsonl"
        cmds = Counter()
        if log.exists():
            for line in log.read_text().splitlines():
                e = json.loads(line)
                if e["kind"] == "command":
                    cmds[f"{e['cmd']}{'' if e['ok'] else '!'}"] += 1
        exc = (res.get("exception_info") or {}).get("exception_type")
        trials.append((t.name, r, exc, cmds))
        print(f"{t.parent.name}/{t.name} reward {r.get('reward')} raw {r.get('raw')} valid {r.get('valid')} "
              f"complete {r.get('complete')} exception {exc} commands {dict(cmds)}")

rewards = [r.get("reward", 0.0) for _, r, _, _ in trials]
raws = [r["raw"] for _, r, _, _ in trials if "raw" in r]
bad = sum(1 for _, r, _, _ in trials if r.get("valid") != 1 and r.get("reward", 0) > 0)
print(f"TRIALS n={len(trials)} errored {sum(1 for t in trials if t[2])} invalid {sum(1 for t in trials if t[1].get('valid') != 1)} "
      f"invalid-but-nonzero {bad} max raw {max(raws, default=float('nan'))}")
if rewards:
    m, h = ci(rewards)
    print(f"CI95 reward {m:.4f} ± {h:.4f}  [{m - h:.4f}, {m + h:.4f}]")
if raws:
    m, h = ci(raws)
    print(f"CI95 raw {m:.3f} ± {h:.3f} food/month  [{m - h:.3f}, {m + h:.3f}]  (naive 7.875, oracle 13.25, nop 4.875)")
