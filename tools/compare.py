"""Model comparison on the paused scored tasks: K independent Harbor trials per (model, task), one setup for every model
(terminus-2 through OpenRouter, the committed tasks, nothing fed forward between trials), then a per-task report in the
task's own units: every trial, mean with a 95% t interval, median, the share of non-zero trials with a Wilson 95%
interval, invalid trials (no reward), wall time and cost. Never averages across tasks.

Run on the droplet with the OpenRouter key (scripts/with-or-key.sh):
  python3 tools/compare.py run --models openrouter/deepseek/deepseek-v4-flash-0731 openrouter/... --k 20 --out /root/compare
  python3 tools/compare.py report /root/compare
Codex on the ChatGPT plan (login from $CODEX_AUTH_JSON_PATH), one setup per model and thinking level:
  python3 tools/compare.py run --agent codex --models gpt-6.1-sol gpt-6-luna --efforts low medium high --k 3 --out /root/sweep/r1
  python3 tools/compare.py labels /root/sweep/r1      failure labels per trial (timeouts, refusals, gaps, docs read, ...)
Every run writes DIR/manifest.json (versions, digests, checksums) and samples droplet load into DIR/load.jsonl.
"""
import argparse
import collections
import glob
import json
import math
import os
import statistics
import subprocess
import sys
import threading
import time
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from climb import CODEX  # noqa: E402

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


def sh(cmd):
    return subprocess.run(cmd, shell=True, capture_output=True, text=True).stdout.strip()


def task_dir(t):
    """A task under tasks/, or a built-in mission demo under tasks-dev/."""
    return ROOT / "tasks" / t if (ROOT / "tasks" / t).exists() else ROOT / "tasks-dev" / t


def manifest(a):
    tasks = {t: sh(f"cd {ROOT} && find {task_dir(t).relative_to(ROOT)} -type f | sort | xargs sha256sum | sha256sum | cut -c1-16") for t in a.tasks}
    return {"started": datetime.now().isoformat(), "argv": sys.argv, "git": sh(f"cd {ROOT} && git rev-parse HEAD 2>/dev/null"),
            "git_dirty": sh(f"cd {ROOT} && git status --porcelain 2>/dev/null"), "harbor": sh(f"{HARBOR} --version"),
            "codex_auth_present": bool(os.environ.get("CODEX_AUTH_JSON_PATH")), "task_checksums": tasks,
            "bridge_sha256": sh(f"cd {ROOT} && cat $(ls bridge/*.py | sort) | sha256sum | cut -d' ' -f1"),
            "images": sh("docker images --digests --format '{{.Repository}}:{{.Tag}} {{.ID}} {{.CreatedAt}}' | grep -i -e bench -e crusader")}


def sample_load(path, stop):
    """CPU steal and load every 10 s, so trials on a busy droplet can be flagged afterwards."""
    prev = None
    with open(path, "a") as f:
        while not stop.wait(10):
            cpu = [int(x) for x in open("/proc/stat").readline().split()[1:]]
            if prev:
                d = [c - p for c, p in zip(cpu, prev)]
                tot = sum(d) or 1
                f.write(json.dumps({"t": round(time.time()), "steal": round(100 * d[7] / tot, 1), "idle": round(100 * d[3] / tot, 1),
                                    "load1": float(open("/proc/loadavg").read().split()[0])}) + "\n")
                f.flush()
            prev = cpu


def setups(a):
    if a.agent == "codex":
        return [(f"{m}@{e}", ["-a", "codex", "-m", f"openai/{m}", *[x.replace("reasoning_effort=medium", f"reasoning_effort={e}") for x in CODEX[4:]]]) for m in a.models for e in a.efforts]
    return [(m.replace("/", "_"), ["-a", "terminus-2", "-m", m]) for m in a.models]


def run(a):
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    (out / f"manifest-{int(time.time())}.json").write_text(json.dumps(manifest(a), indent=1))
    stop = threading.Event()
    threading.Thread(target=sample_load, args=(out / "load.jsonl", stop), daemon=True).start()
    try:
        for task in a.tasks:  # task-major, so a round cut short still has every setup on the first task
            for i, (name, agent) in enumerate(setups(a)):
                job = out / name / task
                if job.exists():
                    print("skip (exists)", job, flush=True)
                    continue
                job.parent.mkdir(parents=True, exist_ok=True)
                cmd = [HARBOR, "run", "-p", str(task_dir(task)), *agent, "-k", str(a.k), "-n", str(a.concurrent), "-o", str(job),
                       *(["--force-build"] if i == 0 else [])]  # the first job per task rebuilds: no stale cached image (old bridge or key)
                print(datetime.now().strftime("%H:%M"), " ".join(cmd), flush=True)
                subprocess.run(cmd)
    finally:
        stop.set()


def report(a):
    for task in sorted({p.parent.parent.name for p in Path(a.out).glob("*/*/*/result.json")}):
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


def ts(iso):
    return datetime.fromisoformat(iso.replace("Z", "+00:00")).timestamp() if iso else None


def jsonl(path):
    if not path.exists():
        return []
    out = []
    for line in open(path):
        try:
            out.append(json.loads(line))
        except ValueError:
            pass
    return out


def label(t, load):
    """One trial's failure labels, from Harbor's result, the bridge's call log and signed log, and the Codex trace."""
    res = json.loads((t / "result.json").read_text())
    exc = res.get("exception_info") or {}
    ag = res.get("agent_execution") or {}
    t0, t1 = ts(ag.get("started_at")), ts(ag.get("finished_at"))
    det = t / "verifier/details.json"
    calls = jsonl(t / "artifacts/var/lib/bench/calls.jsonl")
    log = jsonl(t / "artifacts/var/lib/bench/log.jsonl")
    trace = [d.get("item") or {} for d in jsonl(t / "agent/codex.txt") if d.get("type") == "item.completed"]
    shell = [i for i in trace if i.get("type") == "command_execution"]
    # Codex's JavaScript exec tool calls the MCP tools (tools.mcp__crusader__*) and the shell itself: its inputs are in
    # the session rollouts, not in codex.txt
    js = [p.get("input", "") for f in t.glob("agent/sessions/**/rollout-*.jsonl") for p in
          ((e.get("payload") or {}) for e in jsonl(f)) if p.get("type") == "custom_tool_call"]
    refused = collections.Counter(f"{c['cmd']}: {(c['error'] or '')[:60]}" for c in calls if not c["ok"])
    gaps = [b["t"] - a["t"] - a["ms"] / 1000 for a, b in zip(calls, calls[1:])]
    steal = [x["steal"] for x in load if t0 and t1 and t0 <= x["t"] <= t1]
    ar = res.get("agent_result") or {}
    return {"trial": t.name, "reward": ((res.get("verifier_result") or {}).get("rewards") or {}).get("reward"),
            "raw": json.loads(det.read_text()).get("raw") if det.exists() else None,
            "error": exc.get("exception_type"), "timeout": exc.get("exception_type") == "AgentTimeoutError",
            "agent_s": round(t1 - t0) if t0 and t1 else None, "tokens_in": ar.get("n_input_tokens"), "tokens_out": ar.get("n_output_tokens"),
            "cost": ar.get("cost_usd"), "calls": len(calls), "commands": collections.Counter(c["cmd"] for c in calls).most_common(),
            "refused": refused.most_common(), "build_refused": sum(1 for e in log if e.get("type") == "build_refused"),
            "max_gap_s": round(max(gaps, default=0)), "gaps_over_120s": sum(1 for g in gaps if g > 120),
            "read_docs": any("/bench/docs" in str(i.get("command", "")) for i in shell) or any("/bench/docs" in x for x in js),
            "shell_cmds": len(shell), "shell_errors": sum(1 for i in shell if str(i.get("exit_code")) not in ("0", "None")),
            "mcp_calls": sum(1 for i in trace if i.get("type") == "mcp_tool_call") + sum(x.count("mcp__crusader__") for x in js),
            "steal_mean": round(statistics.mean(steal), 1) if steal else None, "steal_max": max(steal, default=None)}


def labels(a):
    out = Path(a.out)
    load = jsonl(out / "load.jsonl")
    rows = []
    for rj in sorted(glob.glob(f"{out}/*/*/*/*/result.json")):
        t = Path(rj).parent
        setup, task = t.parts[-4], t.parts[-3]
        rows.append({"setup": setup, "task": task, **label(t, load)})
    (out / "labels.json").write_text(json.dumps(rows, indent=1))
    print("setup task trial: reward raw | error | agent_s | calls refused build_refused | max_gap gaps>120 | docs shell_err | steal")
    for r in rows:
        print(f"{r['setup']} {r['task']} {r['trial']}: {r['reward']} {r['raw']} | {r['error'] or '-'} | {r['agent_s']} | {r['calls']} "
              f"{sum(n for _, n in r['refused'])} {r['build_refused']} | {r['max_gap_s']} {r['gaps_over_120s']} | "
              f"{'docs' if r['read_docs'] else 'NO-DOCS'} {r['shell_errors']}/{r['shell_cmds']} | {r['steal_mean']}/{r['steal_max']}")
    top = collections.Counter()
    for r in rows:
        top.update(dict(r["refused"]))
    if top:
        print("most refused across the round:", "; ".join(f"{k} x{v}" for k, v in top.most_common(10)))


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run")
    r.add_argument("--models", nargs="+", required=True)
    r.add_argument("--agent", choices=["terminus-2", "codex"], default="terminus-2")
    r.add_argument("--efforts", nargs="+", default=["medium"], help="codex thinking levels")
    r.add_argument("--tasks", nargs="+", default=TASKS)
    r.add_argument("--k", type=int, default=20)
    r.add_argument("--concurrent", type=int, default=2)
    r.add_argument("--out", required=True)
    for name in ("report", "labels"):
        sub.add_parser(name).add_argument("out")
    a = ap.parse_args()
    {"run": run, "report": report, "labels": labels}[a.cmd](a)
    if a.cmd == "run":
        report(a)
        labels(a)
