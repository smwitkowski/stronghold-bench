"""Hill climb a built-in mission with Codex: each round is a fresh Harbor trial whose instruction carries a report of
every earlier round (its commands, month records and ending, from the signed log). Stops at a win or after --rounds.
A dev experiment, not a benchmark measure. Run on the droplet from the repo root:

  python3 tools/climb.py --task campaign-1 --rounds 5 --seed-job /root/jobs/codex-campaign-1c --out /root/climb
  python3 tools/climb.py report TRIAL_DIR        print one trial's report

The ChatGPT login is read from $CODEX_AUTH_JSON_PATH; the caller copies it in and deletes it afterwards.
"""
import argparse
import collections
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
HARBOR = os.path.expanduser("~/.local/bin/harbor")
CODEX = ["-a", "codex", "-m", "openai/gpt-6.1-sol", "--ak", "web_search=disabled", "--ak", "reasoning_effort=medium", "--ak", "reasoning_summary=detailed",
         "--allow-agent-host", "chatgpt.com", "--allow-agent-host", "auth.openai.com"]


def trial_of(job):
    return next(Path(job).glob("*/*__*"))


def report(trial):
    """A short plain-text account of one trial: ending, month by month numbers, what it did, what was refused."""
    trial = Path(trial)
    ev = [json.loads(line) for line in open(trial / "artifacts/var/lib/bench/log.jsonl")]
    det = json.loads((trial / "verifier/details.json").read_text())
    months = [e for e in ev if e["kind"] == "event" and e["type"] == "month_end"]
    cmds = [e for e in ev if e["kind"] == "command"]
    month = lambda t: 1 + (t or 0) // 800  # noqa: E731  (command ticks count from the start save, 800 per month)
    out = [f"Ending: {det.get('outcome')} at month {det.get('end_month')} (tick {det.get('end_tick')}); score {det.get('reward')}; gold at the end {months[-1]['gold'] if months else '?'}, "
           f"highest gold {max((m['gold'] for m in months), default=0)}."]
    out.append("Month records (month: gold, popularity, people, tax level, tax received; your army vs enemy army; "
               "enemy lords' hp by player where the task tracks them):")
    out.append("  " + "; ".join(
        f"{m['month']}: {m['gold']:g}g pop {m['popularity']:g} people {m['population']} tax {m['tax']} +{m['tax_receipts']:g}"
        + (f" army {m['army']} vs {m['enemy_army']}" if "army" in m else "")
        + (" lord hp " + ",".join(f"p{p}={hp}" for p, hp in m["enemy_lord_hp"].items()) if m.get("enemy_lord_hp") else "")
        for m in months))
    builds = collections.Counter(e["args"].get("type", e["args"].get("building")) for e in cmds if e["cmd"] == "build" and e["ok"])
    refused = collections.Counter(e["building"] for e in ev if e.get("type") == "build_refused")
    out.append("Buildings ordered (accepted by the bridge): " + (", ".join(f"{k} x{v}" for k, v in builds.most_common()) or "none")
               + ("; then refused by the game: " + ", ".join(f"{k} x{v}" for k, v in refused.items()) if refused else ""))
    key = [e for e in cmds if e["ok"] and e["cmd"] in ("set_tax", "set_rations", "attack", "move", "trade", "demolish", "recruit")]
    lines = [f"{month(e.get('tick'))}: {e['cmd']}" + (f" {len(e['args']['unit_ids'])} soldiers" if "unit_ids" in e["args"] else "")
             + f" {json.dumps({k: v for k, v in e['args'].items() if k != 'unit_ids'})}" for e in key]
    runs = []  # the same order repeated back to back in one month: one entry with a count
    for line in lines:
        if runs and runs[-1][0] == line:
            runs[-1][1] += 1
        else:
            runs.append([line, 1])
    out.append("Other commands (month: command, with how many soldiers for move/attack): "
               + "; ".join(line + (f" x{n}" if n > 1 else "") for line, n in runs))
    stalled = [e for e in ev if e.get("type") == "order_stalled"]
    if stalled:
        out.append("Orders the game dropped (soldiers neither moved nor fought): " + "; ".join(
            f"{month(e['ordered_at'])}: {e['cmd']} {e['units']} soldiers"
            + "".join(f" {k} {e[k]}" for k in ("x", "y", "target_id", "building_id") if k in e) + f", still at {e['at']}"
            for e in stalled))
    deaths = [e for e in ev if e.get("type") in ("enemy_lord_died", "lord_died")]
    if deaths:
        out.append("Lord deaths: " + "; ".join(f"{month(e['tick'])}: {e['type']}" + (f" player {e['player']}" if "player" in e else "")
                                             for e in deaths))
    errs = collections.Counter(f"{e['cmd']}: {e.get('error', '')[:90]}" for e in cmds if not e["ok"])
    if errs:
        out.append("Refused commands: " + "; ".join(f"{k} (x{v})" for k, v in errs.most_common(8)))
    log = trial / "agent/codex.txt"
    last = None
    if log.exists():
        for line in open(log):
            try:
                it = json.loads(line).get("item") or {}
            except ValueError:
                continue
            if it.get("type") == "agent_message":
                last = it.get("text", "").strip()
    if last:
        out.append("The agent's last words: " + last.replace("\n", " ")[:600])
    return "\n".join(out), det.get("outcome")


def make_task(task, notes, dest):
    shutil.rmtree(dest, ignore_errors=True)
    shutil.copytree(ROOT / "tasks-dev" / task, dest)
    ins = dest / "instruction.md"
    if notes:
        ins.write_text(ins.read_text().rstrip() + "\n\n## Your earlier attempts at this mission\n\n"
                       "You have played this exact mission before, from the same start. Each attempt below "
                       "is a report from its game log. Learn from them and try a better plan this time.\n\n" + notes + "\n")


def cmd_climb(a):
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    notes, n = [], 0
    if a.seed_job:
        text, _ = report(trial_of(a.seed_job))
        notes.append(f"### Attempt 1\n{text}")
    for r in range(len(notes) + 1, len(notes) + 1 + a.rounds):
        task_dir = out / f"{a.task}-r{r}"
        make_task(a.task, "\n\n".join(notes), task_dir)
        job = out / f"job-r{r}"
        first = r == len(notes) + 1 and not a.seed_job or r == 2 and a.seed_job
        res = subprocess.run([HARBOR, "run", "-p", str(task_dir), *CODEX, *(["--force-build"] if first else []), "-o", str(job)],
                             capture_output=True, text=True)  # first round rebuilds, so no stale cached task image is used
        try:
            trial = trial_of(job)
            text, outcome = report(trial)
        except (StopIteration, FileNotFoundError) as e:
            print(f"round {r}: no result ({e}); harbor said {res.stdout[-400:]}", flush=True)
            break
        notes.append(f"### Attempt {r}\n{text}")
        (out / f"report-r{r}.txt").write_text(text + "\n")
        subprocess.run([sys.executable, str(ROOT / "tools/film.py"), "job", str(job), "--out", str(out / f"film-r{r}")],
                       capture_output=True)
        print(f"round {r}: {text.splitlines()[0]}", flush=True)
        n += 1
        if outcome == "won" and not a.all_rounds:
            break
    print(f"CLIMB done: {n} rounds")


if __name__ == "__main__":
    if sys.argv[1:2] == ["report"]:
        print(report(sys.argv[2])[0])
        sys.exit(0)
    p = argparse.ArgumentParser()
    p.add_argument("--task", default="campaign-1")
    p.add_argument("--rounds", type=int, default=5)
    p.add_argument("--seed-job", help="an earlier Harbor job of this task to report as attempt 1")
    p.add_argument("--out", default="/root/climb")
    p.add_argument("--all-rounds", action="store_true", help="keep climbing after a win (a speed score can still improve)")
    cmd_climb(p.parse_args())
