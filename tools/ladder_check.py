"""Skirmish ladder admission (goal ladder-and-learning, 2026-11-05). A rung is a tasks/skirmish-*-real-v2 task (the gated
versions, whose build menu refuses what the game's menu hides; G2 of the SDK parity program moved both ladders there;
candidates that failed admission live in tasks-dev/) scored with
skirmish_win (months left at the enemy lord's death). It is admitted when, from its recorded live runs:
  - nop (no commands) scores 0 on >= 5 runs                                   (tests/calibration.json "nop")
  - the winning bot (solution/solve.py) wins on seed 1 with >= 3 identical runs (calibration.json "oracle")
  - the bot wins on >= 4 of seeds 1-5                                         (tests/seed_sweep.json "oracle@2".."oracle@5")
  - the naive bot's median is below the winning bot's                         (calibration.json "naive")
The runs come from `real_smoke.py calibrate` (add --seed S for the sweep). The ladder passes with >= 4 admitted rungs,
the Rat among them. Rungs print easy to hard by the bot's median months left on seeds 1-5.
Goal ladders-level6 (2026-11-09) moved both ladders to sdk_level 6, which offers every G1-G6 command: each rung is its v2
task plus "sdk_level": 6 (skirmish-ai-real-v7, skirmish-{pig,snake,saladin,wolf}-real-v3, tasks-dev/trail-{1,2,4,6}-v3),
calibrated afresh with the same v2 bots. The frozen v2 rungs stay checkable as a fixed baseline with --v2.
  python3 tools/ladder_check.py --all     the level-6 skirmish ladder; the Rat rule names skirmish-ai-real-v7
  python3 tools/ladder_check.py --trail   the level-6 Crusader Trail ladder (the Rat rule does not apply); same admission
                                          rule, metric mission_months_left, missions in order
  python3 tools/ladder_check.py --v2 [--trail]   the same ladders on the frozen v2 rungs (Rat: skirmish-ai-real-v2)
  python3 tools/ladder_check.py TASK ...  any rungs (the Rat rule then accepts either Rat)"""
import json
import statistics
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def rung(task):
    d = (ROOT / "tasks" / task if (ROOT / "tasks" / task).exists() else ROOT / "tasks-dev" / task) / "tests"
    exp = json.loads((d / "expected.json").read_text())
    cal = json.loads((d / "calibration.json").read_text())
    sweep = json.loads((d / "seed_sweep.json").read_text()) if (d / "seed_sweep.json").exists() else {}
    nop, naive, bot = cal.get("nop", []), cal.get("naive", []), cal.get("oracle", [])
    seeds = {1: statistics.median(bot) if bot else None, **{s: (sweep.get(f"oracle@{s}") or [None])[0] for s in range(2, 6)}}
    won = [s for s, v in seeds.items() if v]
    why = []
    if exp["metric"] not in ("skirmish_win", "mission_months_left"):
        why.append(f"metric {exp['metric']}")
    if len(nop) < 5 or any(nop):
        why.append(f"nop {nop}")
    if len(bot) < 3 or len(set(bot)) != 1 or not bot[0]:
        why.append(f"bot on seed 1 {bot}")
    if len(won) < 4:
        why.append(f"bot won seeds {won} of 1-5")
    if not naive or not bot or statistics.median(naive) >= statistics.median(bot):
        why.append(f"naive {naive} not below bot")
    return {"task": task, "admitted": not why, "why": why, "nop": nop[:1], "naive": statistics.median(naive) if naive else None,
            "bot": seeds, "won": len(won), "median": statistics.median(v or 0 for v in seeds.values())}


SKIRMISH = ("ai", "pig", "snake", "saladin", "wolf")  # the rung names; caliph was rejected (tasks-dev)
TRAIL = (1, 2, 4, 6)  # trail 3, 5, 7 and 8 were rejected (no winning bot, or nop wins)
LEVEL6 = {"skirmish": [f"skirmish-{n}-real-{'v7' if n == 'ai' else 'v3'}" for n in SKIRMISH],
          "trail": [f"trail-{n}-v3" for n in TRAIL], "rat": "skirmish-ai-real-v7"}
V2 = {"skirmish": [f"skirmish-{n}-real-v2" for n in SKIRMISH], "trail": [f"trail-{n}-v2" for n in TRAIL],
      "rat": "skirmish-ai-real-v2"}
RATS = (LEVEL6["rat"], V2["rat"])


def main(tasks, in_order=False, rats=RATS):
    rows = [rung(t) for t in tasks] if in_order else sorted((rung(t) for t in tasks), key=lambda r: -r["median"])
    for r in rows:
        print(f"{'RUNG ADMITTED' if r['admitted'] else 'RUNG REJECTED'} {r['task']}: bot seeds 1-5 {r['bot']} "
              f"(won {r['won']}/5, median {r['median']}), naive {r['naive']}, nop {r['nop']}"
              + (f" -- {'; '.join(r['why'])}" if r["why"] else ""))
    ok = [r["task"] for r in rows if r["admitted"]]
    good = len(ok) >= 4 and (any(r in ok for r in rats) or not any(t.startswith("skirmish") for t in tasks))
    print(f"LADDER {'PASS' if good else 'FAIL'} {len(ok)} admitted: {', '.join(ok)}")
    return 0 if good else 1


if __name__ == "__main__":
    args = sys.argv[1:] or ["--all"]  # G7: no arguments means the whole skirmish ladder (it used to check an empty list)
    lad = V2 if "--v2" in args else LEVEL6
    trail = "--trail" in args
    if set(args) <= {"--all", "--trail", "--v2"}:
        sys.exit(main(lad["trail"], in_order=True) if trail else main(lad["skirmish"], rats=(lad["rat"],)))
    sys.exit(main(args))
