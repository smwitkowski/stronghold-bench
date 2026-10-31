"""Model comparison on the paused scored tasks: K independent Harbor trials per (model, task), one setup for every model
(terminus-2 through OpenRouter, the committed tasks, nothing fed forward between trials), then a per-task report in the
task's own units: every trial, mean with a 95% t interval, median, the share of non-zero trials with a Wilson 95%
interval, invalid trials (no reward), wall time and cost. Never averages across tasks.

Run on the droplet with the OpenRouter key (scripts/with-or-key.sh):
  python3 tools/compare.py run --models openrouter/deepseek/deepseek-v4-flash-0731 openrouter/... --k 20 --out /root/compare
  python3 tools/compare.py report /root/compare
"""
import argparse
import glob
import json
import math
import os
import statistics
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
HARBOR = os.path.expanduser("~/.local/bin/harbor")
TASKS = ["econ-food-rate-real", "crisis-recovery-real", "econ-tax-floor-real", "defense-siege-real", "skirmish-ai-real"]


def wilson(k, n, z=1.96):
    if not n:
        return float("nan"), float("nan")
    p, d = k / n, 1 + z * z / n
    c, h = (p + z * z / (2 * n)) / d, z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / d
    return max(0.0, c - h), min(1.0, c + h)


def t_ci(xs):
    if len(xs) < 2:
        return float("nan")
    t = {1: 12.706, 2: 4.303, 3: 3.182, 4: 2.776, 5: 2.571, 6: 2.447, 7: 2.365, 8: 2.306, 9: 2.262}.get(len(xs) - 1, 2.0 if len(xs) < 30 else 1.96)
    return t * statistics.stdev(xs) / math.sqrt(len(xs))


def run(a):
    for model in a.models:
        for task in a.tasks:
            job = Path(a.out) / model.replace("/", "_") / task
            if job.exists():
                print("skip (exists)", job, flush=True)
                continue
            job.parent.mkdir(parents=True, exist_ok=True)
            cmd = [HARBOR, "run", "-p", str(ROOT / "tasks" / task), "-a", "terminus-2", "-m", model,
                   "-k", str(a.k), "-n", str(a.concurrent), "-o", str(job)]
            print(" ".join(cmd), flush=True)
            subprocess.run(cmd)


def report(a):
    for task in TASKS:
        rows = []
        for model_dir in sorted(Path(a.out).iterdir()):
            trials = []
            for rj in glob.glob(f"{model_dir}/{task}/*/*/result.json"):
                t = Path(rj).parent
                rw = t / "verifier/reward.json"
                det = t / "verifier/details.json"
                res = json.loads(Path(rj).read_text())
                cost = (res.get("agent_result") or {}).get("cost_usd")
                raw = json.loads(det.read_text()).get("raw") if det.exists() else None
                trials.append({"reward": json.loads(rw.read_text())["reward"] if rw.exists() else None, "raw": raw, "cost": cost})
            if not trials:
                continue
            ok = [t["reward"] for t in trials if t["reward"] is not None]
            nz = sum(1 for r in ok if r > 0)
            lo, hi = wilson(nz, len(ok))
            costs = [t["cost"] for t in trials if t["cost"] is not None]
            rows.append(f"  {model_dir.name}: n {len(ok)} (+{len(trials) - len(ok)} invalid); mean {statistics.mean(ok) if ok else float('nan'):.3f}"
                        f" ± {t_ci(ok):.3f}; median {statistics.median(ok) if ok else float('nan'):.3f}; non-zero {nz}/{len(ok)}"
                        f" [{lo:.2f}, {hi:.2f}]; cost ${sum(costs):.2f}; all {sorted(round(r, 3) for r in ok)}")
        if rows:
            print(task)
            print("\n".join(rows))


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run")
    r.add_argument("--models", nargs="+", required=True)
    r.add_argument("--tasks", nargs="+", default=TASKS)
    r.add_argument("--k", type=int, default=20)
    r.add_argument("--concurrent", type=int, default=2)
    r.add_argument("--out", required=True)
    rp = sub.add_parser("report")
    rp.add_argument("out")
    a = ap.parse_args()
    (run if a.cmd == "run" else report)(a)
    if a.cmd == "run":
        report(a)
