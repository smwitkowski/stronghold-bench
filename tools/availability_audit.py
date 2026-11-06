"""Availability audit (parity program G1, S2). Run on the droplet from the repo root:

  python3 tools/availability_audit.py

For every task with tests/expected.json (tasks/ and tasks-dev/) it loads the task's save in a cold container and asks the
game which of the bridge's buildings its menu hides (isMapperAvailable, through the placement probe) and which troops
(MapPropertiesState troop flags). A task on a map that hides something must either run with the availability gate on
(Game.menu) or be a frozen old version with a gated successor on the same save. Every gated task on such a map must carry
fresh calibration: the same policies and run counts as its v1's calibration.json (3 nop runs if v1 has none), with
expected.json's baseline and oracle set from them as check_calibration --write rounds them. Real-time tasks are exempt. Prints
AUDIT PASS or AUDIT FAIL and one line per task.
"""
import json
import math
import os
import statistics
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "bridge"))
import real_game as g  # noqa: E402

CONTAINER = os.environ.get("CRUSADER_CONTAINER", "sc-audit")
g.CONTAINER = CONTAINER


def hidden_on(save):
    subprocess.run(["docker", "rm", "-f", CONTAINER], capture_output=True)
    cid = subprocess.run(["docker", "run", "-d", "--name", CONTAINER, "crusader-base:1.41"], check=True,
                         capture_output=True, text=True).stdout.strip()
    os.environ["BENCH_CONTAINER_ID"] = cid
    try:
        p = g.load_save(save, seed=1)
        out = sorted(b for b in g.BUILDINGS if g.game_refuses(b, 200, 200, p, menu=True) == g.HIDDEN)
        out += sorted(u for u in (*g.RECRUITABLE, *g.MERCENARIES) if not g.troop_offered(u, p))
        return out
    finally:
        subprocess.run(["docker", "rm", "-f", CONTAINER], capture_output=True)


def gate_on(scen):
    """The same rule as real_game.Game.menu."""
    return bool(scen.get("availability"))


tasks = []
for exp_path in sorted(ROOT.glob("tasks*/*/tests/expected.json")):
    if exp_path.parts[-3].endswith(("-redteam", "-probe")):
        continue  # generated copies, not in git
    exp = json.loads(exp_path.read_text())
    scen = json.loads((ROOT / f"bridge/scenarios/{exp['scenario']}.json").read_text())
    if "save" not in scen:
        continue  # the simulator backend: no game map, nothing hidden
    tasks.append((exp_path.parent.parent, exp, scen))

cache = {}
for _, _, scen in tasks:
    if scen["save"] not in cache:
        cache[scen["save"]] = hidden_on(scen["save"])
        print(f"save {scen['save']}: hides {cache[scen['save']] or 'nothing'}", flush=True)

ok_all = True
for task, exp, scen in tasks:
    hidden, gated = cache[scen["save"]], gate_on(scen)
    if not hidden:
        verdict, ok = "map hides nothing", True
    elif gated and scen.get("realtime"):
        ok, verdict = True, "gated; real-time task (an hour per run, never calibrated or replayable, like its v1)"
    elif gated:
        cal_path = task / "tests/calibration.json"
        cal = json.loads(cal_path.read_text()) if cal_path.exists() else {}
        old = task.parent / task.name.removesuffix("-v2") / "tests/calibration.json"
        want = {k: len(v) for k, v in json.loads(old.read_text()).items() if v} if old.exists() else {"nop": 3}
        got = {k: len(cal.get(k, [])) for k in want}
        nop, orc = cal.get("nop", []), sorted(cal.get("oracle", []))
        ok = (got == want and len(nop) >= 3 and exp["baseline"] == math.ceil(max(nop) * 1e4) / 1e4
              and (not orc or exp["oracle"] == math.floor(statistics.median(orc) * 1e4) / 1e4))
        verdict = (f"gated, fresh calibration {got} (v1 had {want}): nop max {max(nop, default=None)} -> baseline "
                   f"{exp['baseline']}; oracle median {statistics.median(orc) if orc else None} -> {exp['oracle']}")
    else:
        succ = [t.name for t, e, s in tasks if s["save"] == scen["save"] and gate_on(s) and t != task]
        ok = bool(succ)
        verdict = f"frozen old version without the gate; gated successor {succ or 'MISSING'}"
    ok_all &= ok
    print(f"{'ok  ' if ok else 'FAIL'} {task.parent.name}/{task.name} ({scen['save']}): {verdict}")
print(f"AUDIT {'PASS' if ok_all else 'FAIL'} {len(tasks)} tasks, {sum(1 for h in cache.values() if h)} of {len(cache)} saves hide something")
sys.exit(0 if ok_all else 1)
