"""Check a real task's calibration (tests/calibration.json, written by tools/real_smoke.py calibrate).

  python3 scripts/check_calibration.py tasks/econ-food-rate-real [--write]

Rules (docs/program.md): the oracle value is the median of >= 5 oracle runs; >= 5 naive-bot runs sit
strictly between nop and the oracle with oracle - naive >= 3 pooled SD; nop is the idle town run out to
the horizon (its highest run is the baseline, so nop never scores above 0); the oracle's coefficient of
variation is reported. --write sets expected.json's oracle and baseline (rounded toward each other's
outside so the median oracle run scores exactly 1.0 and every nop run 0.0) and refreshes the file hashes.
"""
import hashlib
import json
import math
import statistics
import sys
from pathlib import Path

task = Path(sys.argv[1])
root = Path(__file__).resolve().parent.parent
cal = json.loads((task / "tests/calibration.json").read_text())
exp_path = task / "tests/expected.json"
exp = json.loads(exp_path.read_text())
oracle, naive, nop = cal.get("oracle", []), cal.get("naive", []), cal.get("nop", [])
med, base = statistics.median(oracle), max(nop)
sd_o, sd_n = statistics.stdev(oracle), statistics.stdev(naive)
pooled = math.sqrt(((len(oracle) - 1) * sd_o ** 2 + (len(naive) - 1) * sd_n ** 2) / (len(oracle) + len(naive) - 2))
cv = sd_o / statistics.mean(oracle)
naive_mean = statistics.mean(naive)
oracle_pt, base_pt = math.floor(med * 1e4) / 1e4, math.ceil(base * 1e4) / 1e4

if "--write" in sys.argv:
    def sha(p):
        return hashlib.sha256((root / p).read_bytes()).hexdigest()
    scen = json.loads((root / f"bridge/scenarios/{exp['scenario']}.json").read_text())
    mod = "bridge/ucp3/bench-bridge-0.1.0"
    exp["scenario_sha256"] = sha(f"bridge/scenarios/{exp['scenario']}.json")
    exp["pins"]["module_sha256"] = sha(f"{mod}/init.lua") + ":" + sha(f"{mod}/definition.yml")
    exp["pins"]["save_sha256"] = sha(f"bridge/saves/{scen['save']}.sav")
    exp["oracle"], exp["baseline"] = oracle_pt, base_pt
    exp_path.write_text(json.dumps(exp, indent=1) + "\n")

checks = {
    ">= 5 oracle runs": len(oracle) >= 5,
    ">= 5 naive runs": len(naive) >= 5,
    ">= 1 nop run": len(nop) >= 1,
    "nop < naive < oracle": base < naive_mean < med,
    "oracle - naive >= 3 pooled SD": med - naive_mean >= 3 * pooled,
    "expected.json oracle = oracle median": exp["oracle"] == oracle_pt,
    "expected.json baseline = nop": exp["baseline"] == base_pt,
}
for name, ok in checks.items():
    print(f"{'ok  ' if ok else 'FAIL'} {name}")
summary = (f"oracle median {med:.3f} (n={len(oracle)}, CV {cv:.3f}), naive mean {naive_mean:.3f} (sd {sd_n:.3f}, n={len(naive)}), "
           f"nop {base:.3f} (n={len(nop)}), margin {med - naive_mean:.3f} = "
           f"{(med - naive_mean) / pooled if pooled else math.inf:.1f} pooled SD")
print(("CALIBRATION PASS " if all(checks.values()) else "CALIBRATION FAIL ") + summary)
sys.exit(0 if all(checks.values()) else 1)
