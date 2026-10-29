"""Run a dev (sim) task's oracle (or nothing) against a local bridge for several seeds and score it.

  .venv/bin/python scripts/calibrate.py econ-food-rate [--nop] [--seeds 5] [--write]

--write stores the oracle's worst seed as the task's 1.0 point and refreshes the scenario hash.
"""
import argparse, hashlib, json, os, subprocess, sys, tempfile, time, urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "verifier"))
from score import METRICS, read_log  # noqa: E402

ap = argparse.ArgumentParser()
ap.add_argument("task"); ap.add_argument("--nop", action="store_true"); ap.add_argument("--seeds", type=int, default=5)
ap.add_argument("--write", action="store_true")
a = ap.parse_args()
exp = json.loads((ROOT / "tasks-dev" / a.task / "tests" / "expected.json").read_text())
raws = []
for seed in range(a.seeds):
    d = tempfile.mkdtemp()
    env = {**os.environ, "SCENARIO": exp["scenario"], "DATA_DIR": d, "BENCH_LOG_KEY": exp["log_key"],
           "SEED": str(seed), "PORT": "18766"}
    srv = subprocess.Popen([sys.executable, "server.py"], cwd=ROOT / "bridge", env=env,
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    for _ in range(50):
        try:
            urllib.request.urlopen("http://127.0.0.1:18766/health"); break
        except OSError:
            time.sleep(0.1)
    if not a.nop:
        subprocess.run([sys.executable, ROOT / "tasks-dev" / a.task / "solution" / "solve.py"], check=True,
                       env={**env, "CRUSADER_URL": "http://127.0.0.1:18766", "PYTHONPATH": str(ROOT / "sdk")})
    srv.terminate(); srv.wait()
    entries = read_log(f"{d}/log.jsonl", exp["log_key"].encode())
    evs = [e for e in entries if e["kind"] == "event"]
    months = [e for e in evs if e["type"] == "month_end"]
    firsts = {}
    for e in evs:
        firsts.setdefault(e["type"], e)
    raw, gate = METRICS[exp["metric"]](months, firsts, entries[0], exp.get("params", {}))
    last = months[-1] if months else {}
    print(f"seed {seed}: raw={raw:.3f} gate={gate} last_month={ {k: last.get(k) for k in ('month','population','popularity','food_produced','tax_income','gold')} }")
    raws.append(raw if gate else 0.0)
print(f"mean raw {sum(raws) / len(raws):.3f}  min {min(raws):.3f}")
if a.write and not a.nop:
    path = ROOT / "tasks-dev" / a.task / "tests" / "expected.json"
    exp["oracle"] = int(min(raws) * 1e4) / 1e4  # round down so the oracle itself scores 1.0
    exp["scenario_sha256"] = hashlib.sha256((ROOT / "bridge" / "scenarios" / f"{exp['scenario']}.json").read_bytes()).hexdigest()
    path.write_text(json.dumps(exp, indent=1) + "\n")
    print(f"wrote {path}")
