"""Skirmish ladder admission (goal ladder-and-learning, 2026-11-05). A rung is a tasks/skirmish-*-real-v2 task (the gated
versions, whose build menu refuses what the game's menu hides; G2 of the SDK parity program moved both ladders there;
candidates that failed admission live in tasks-dev/) scored with
skirmish_win (months left at the enemy lord's death). It is admitted when, from its recorded live runs:
  - nop (no commands) scores 0 on >= 5 runs                                   (tests/calibration.json "nop")
  - the winning bot (solution/solve.py) wins on seed 1 with >= 3 identical runs (calibration.json "oracle")
  - the bot wins on >= 4 of seeds 1-5                                         (tests/seed_sweep.json "oracle@2".."oracle@5")
  - the naive bot's median is below the winning bot's                         (calibration.json "naive")
The runs come from `real_smoke.py calibrate` (add --seed S for the sweep). The ladder passes with >= 4 admitted rungs,
the Rat (skirmish-ai-real-v2) among them. Rungs print easy to hard by the bot's median months left on seeds 1-5.
  python3 tools/ladder_check.py --all     (or: tools/ladder_check.py TASK ...)
  python3 tools/ladder_check.py --trail   the Crusader Trail ladder (tasks*/trail-N-v2 with a calibration.json; the Rat rule
                                          does not apply); same admission rule, metric mission_months_left"""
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


def main(tasks, in_order=False):
    rows = [rung(t) for t in tasks] if in_order else sorted((rung(t) for t in tasks), key=lambda r: -r["median"])
    for r in rows:
        print(f"{'RUNG ADMITTED' if r['admitted'] else 'RUNG REJECTED'} {r['task']}: bot seeds 1-5 {r['bot']} "
              f"(won {r['won']}/5, median {r['median']}), naive {r['naive']}, nop {r['nop']}"
              + (f" -- {'; '.join(r['why'])}" if r["why"] else ""))
    ok = [r["task"] for r in rows if r["admitted"]]
    good = len(ok) >= 4 and ("skirmish-ai-real-v2" in ok or not any(t.startswith("skirmish") for t in tasks))
    print(f"LADDER {'PASS' if good else 'FAIL'} {len(ok)} admitted: {', '.join(ok)}")
    return 0 if good else 1


if __name__ == "__main__":
    args = sys.argv[1:] or ["--all"]  # G7: no arguments means the whole skirmish ladder (it used to check an empty list)
    if args == ["--all"]:
        args = sorted(p.parent.parent.name for p in ROOT.glob("tasks*/skirmish-*-real-v2/tests/expected.json"))  # tasks-dev: rejected
    elif args == ["--trail"]:  # the Crusader Trail ladder: missions in order, scored in months left at the win
        args = sorted((p.parent.parent.name for p in ROOT.glob("tasks*/trail-*-v2/tests/calibration.json")
                       if p.parent.parent.name.split("-")[1].isdigit() and len(p.parent.parent.name.split("-")) == 3),
                      key=lambda t: int(t.split("-")[1]))
    sys.exit(main(args, in_order=sys.argv[1:] == ["--trail"]))
