"""Condense the trials of a sweep round into one markdown bundle for outside reviewers (strategy advice):
the task text, then per trial the outcome, the month records and the agent's trace (its messages, reasoning
summaries, code and the start of each tool result).
  python3 tools/review_bundle.py ROUND_DIR TASK OUT.md [--obs 600] [--code 1500]"""
import argparse
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
ap = argparse.ArgumentParser()
ap.add_argument("round")
ap.add_argument("task")
ap.add_argument("out")
ap.add_argument("--obs", type=int, default=600)
ap.add_argument("--code", type=int, default=1500)
a = ap.parse_args()

task = ROOT / "tasks" / a.task if (ROOT / "tasks" / a.task).exists() else ROOT / "tasks-dev" / a.task
out = [f"# Review bundle: {a.task}\n", "## Task instruction\n", (task / "instruction.md").read_text(),
       "\n## Agent reference (/bench/docs/README.md)\n", (task / "environment/docs/README.md").read_text()]
MONTH_KEYS = ("month", "gold", "army", "enemy_army", "enemy_buildings", "enemy_lord_hp", "popularity", "population",
              "food_stock", "tax", "rations", "lord_alive")
for trial in sorted(Path(a.round).glob(f"*/{a.task}/*/{a.task}__*")):
    model = trial.parts[-4]
    if not (trial / "verifier/details.json").exists():  # still running
        continue
    log = [json.loads(l) for l in open(trial / "artifacts/var/lib/bench/log.jsonl")]
    details = json.loads((trial / "verifier/details.json").read_text())
    events = [(r.get("type"), r.get("tick")) for r in log if r.get("kind") == "event" and r.get("type") != "month_end"]
    cmds = {}
    for r in log:
        if r.get("kind") == "command":
            cmds[r.get("cmd")] = cmds.get(r.get("cmd"), 0) + 1
    out += [f"\n\n---\n\n## Trial {trial.name} ({model})\n",
            f"Outcome: {details.get('outcome') or 'no result'} at tick {details.get('end_tick')} (month {details.get('end_month')}); "
            f"reward {details.get('reward')}. Commands: {cmds}. Events: {events[:40]}\n",
            "\n### Month records\n", "| " + " | ".join(MONTH_KEYS) + " |", "|" + "---|" * len(MONTH_KEYS)]
    for r in log:
        if r.get("type") == "month_end":
            out.append("| " + " | ".join(str(r.get(k, "")) for k in MONTH_KEYS) + " |")
    out.append("\n### Agent trace\n")
    traj = json.loads((trial / "agent/trajectory.json").read_text())
    for s in traj["steps"]:
        if s.get("source") != "agent":
            continue
        if s.get("reasoning_content"):
            out.append(f"*reasoning:* {s['reasoning_content'].strip()}")
        if s.get("message", "").strip():
            out.append(f"**agent:** {s['message'].strip()}")
        for c in s.get("tool_calls") or []:
            arg = c.get("arguments", {})
            code = arg.get("input") or arg.get("cmd") or json.dumps(arg)
            out.append(f"```\n{str(code)[:a.code]}\n```")
        for o in (s.get("observation") or {}).get("results", []):
            out.append(f"> result: {str(o.get('content'))[:a.obs]}".replace("\n", " "))
    fm = traj.get("final_metrics", {})
    out.append(f"\n(agent cost ${fm.get('total_cost_usd', 0):.2f}, {fm.get('total_steps')} steps)")
Path(a.out).write_text("\n".join(out) + "\n")
print(a.out, len("\n".join(out)), "chars")
