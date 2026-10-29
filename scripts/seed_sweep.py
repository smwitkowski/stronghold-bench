"""Report the reference bots over scenario seeds (tests/seed_sweep.json from
`tools/real_smoke.py calibrate <bot> 1 --seed S`, plus the task seed's tests/calibration.json).
  python3 scripts/seed_sweep.py tasks/econ-food-rate-real
Prints raw food/month per seed, whether oracle > naive > nop holds at each seed, and the oracle's CV."""
import json
import statistics
import sys
from pathlib import Path

task = Path(sys.argv[1])
cal = json.loads((task / "tests/calibration.json").read_text())
sweep = json.loads((task / "tests/seed_sweep.json").read_text())
seed = json.loads((task / "../../bridge/scenarios/econ-food-rate-real.json").resolve().read_text())["seed"]
rows = {seed: {b: statistics.median(cal[b]) for b in ("oracle", "naive", "nop")}}
for k, v in sweep.items():
    bot, s = k.split("@")
    rows.setdefault(int(s), {})[bot] = statistics.median(v)
held = 0
for s in sorted(rows):
    r = rows[s]
    ok = all(b in r for b in ("oracle", "naive", "nop")) and r["oracle"] > r["naive"] > r["nop"]
    held += ok
    print(f"seed {s}{' (task)' if s == seed else ''}: oracle {r.get('oracle')} naive {r.get('naive')} nop {r.get('nop')} "
          f"{'ordered' if ok else 'ORDER FAILS'}")
oracles = [r["oracle"] for r in rows.values() if "oracle" in r]
cv = statistics.stdev(oracles) / statistics.mean(oracles) if len(oracles) > 1 else float("nan")
print(f"SEED-SWEEP {len(rows)} seeds {sorted(rows)}: oracle mean {statistics.mean(oracles):.3f} CV {cv:.3f}; "
      f"ordering holds at {held}/{len(rows)}")
