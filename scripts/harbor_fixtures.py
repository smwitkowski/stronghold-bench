"""Harbor check for the raw-unit rewards (docs/program.md, "Scoring decision"): every fixture of every real task gets
its expected raw reward. For each task, the newest job /root/jobs/<prefix>-<short>-{oracle,nop} must have reward.json
reward == expected.json "oracle" (the calibrated oracle median) or "baseline" (the nop value), and details.json valid 1
and complete 1. Usage: python3 scripts/harbor_fixtures.py PREFIX   (run on the droplet)"""
import glob
import json
import os
import sys
from pathlib import Path

root = Path(__file__).resolve().parent.parent
prefix = sys.argv[1]
SHORT = {"econ-food-rate-real": "econ", "crisis-recovery-real": "crisis", "econ-tax-floor-real": "tax",
         "defense-siege-real": "siege", "skirmish-ai-real": "sk"}
ok = n = 0
for task, short in SHORT.items():
    exp = json.loads((root / "tasks" / task / "tests/expected.json").read_text())
    for fixture, key in (("oracle", "oracle"), ("nop", "baseline")):
        n += 1
        jobs = sorted(glob.glob(f"/root/jobs/{prefix}-{short}-{fixture}/*/"), key=os.path.getmtime)
        trial = glob.glob(f"{jobs[-1]}*/verifier/") if jobs else []
        if not trial:
            print(f"FAIL {task} {fixture}: no job")
            continue
        reward = json.load(open(trial[0] + "reward.json"))
        details = json.load(open(trial[0] + "details.json"))
        good = (abs(reward["reward"] - exp[key]) < 1e-4 and details.get("valid") == 1 and details.get("complete") == 1
                and set(reward) == {"reward"})
        ok += good
        print(f"{'ok  ' if good else 'FAIL'} {task} {fixture}: reward {reward['reward']} expected {exp[key]} "
              f"valid {details.get('valid')} complete {details.get('complete')} ({jobs[-1].split('/')[-2]})")
print(f"HARBOR-FIXTURES {'PASS' if ok == n else 'FAIL'} {ok}/{n}")
sys.exit(0 if ok == n else 1)
