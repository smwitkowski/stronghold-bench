"""Film finished Harbor trials for the replay page, on the droplet. Scored runs draw the screen only about once every
1000 frames, so their live recording barely moves; this replays each finished trial's signed log with every frame
drawn (tools/film.py run replay), checks the replay equals the trial (film.py compare) and bundles it for
tools/replay.html (tools/replay_data.py) into OUT/<trial>/ (data.json + film.mp4). tools/live.py runs it every few
minutes and copies OUT to the Mac's logs/replays.
  python3 tools/auto_film.py [--out /root/film/auto] [--since-hours H]
Only trials finished after the first run (OUT/.since) are filmed, unless --since-hours reaches further back. It does
nothing while a trial is running (a film would compete with it for CPU) and films one trial at a time. A trial whose
replay differs, or fails, is listed in OUT/.failed with the reason and not retried."""
import argparse
import fcntl
import json
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
JOBS = Path("/root/jobs")


def running():
    names = subprocess.run(["docker", "ps", "--format", "{{.Names}}"], capture_output=True, text=True).stdout.split()
    return any(n.endswith("__env-game-1") for n in names)


def film(trial, out):
    log = trial / "artifacts/var/lib/bench/log.jsonl"
    task = json.loads(log.open().readline())["scenario"]
    work = out / f".work-{trial.name}"
    work.mkdir(parents=True, exist_ok=True)
    mp4, rec = work / "film.mp4", work / "records.json"
    sys.path.insert(0, str(HERE))
    from film import QUIET_FILM
    env = {"BENCH_REPLAY": str(log), "BENCH_SIDE": f"autofilm-{trial.name.lower()}"}
    r = subprocess.run([sys.executable, str(HERE / "film.py"), "run", "replay", "--task", task, "--out", str(mp4),
                        "--records", str(rec), *QUIET_FILM.get(task, [])], env={**__import__("os").environ, **env},
                       capture_output=True, text=True, timeout=3 * 3600)
    if r.returncode:
        return f"film failed: {r.stderr[-300:].strip()}"
    c = subprocess.run([sys.executable, str(HERE / "film.py"), "compare", str(log), str(rec)], capture_output=True, text=True)
    if c.returncode:
        return f"replay differs: {c.stdout.strip().splitlines()[0][-300:]}"
    title = f"{task} - {trial.parent.parent.name} - {trial.name}"
    b = subprocess.run([sys.executable, str(HERE / "replay_data.py"), str(trial), str(mp4), str(out / trial.name),
                        "--title", title], capture_output=True, text=True)
    if b.returncode:
        return f"bundle failed: {b.stderr[-300:].strip()}"
    subprocess.run(["rm", "-rf", str(work)])
    return None


def main(a):
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    lock = open(out / ".lock", "w")
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        return print("AUTOFILM busy: another auto_film is running")
    since_f = out / ".since"
    if not since_f.exists():
        since_f.write_text(str(time.time()))
    since = float(since_f.read_text()) - a.since_hours * 3600
    failed_f = out / ".failed"
    failed = {l.split("\t")[0] for l in failed_f.read_text().splitlines()} if failed_f.exists() else set()
    todo = sorted((t for t in JOBS.glob("*/*/*__*")
                   if (t / "verifier/details.json").exists() and (t / "artifacts/var/lib/bench/log.jsonl").exists()
                   and (t / "verifier/details.json").stat().st_mtime > since
                   and not (out / t.name / "data.json").exists() and t.name not in failed),
                  key=lambda t: (t / "verifier/details.json").stat().st_mtime)
    for t in todo:
        if running():
            return print(f"AUTOFILM waiting: a trial is running ({len(todo)} to film)")
        why = film(t, out)
        print(f"AUTOFILM {t.name}: {why or 'filmed'}", flush=True)
        if why:
            with open(failed_f, "a") as f:
                f.write(f"{t.name}\t{why}\n")
    print(f"AUTOFILM done: {len(todo)} trial(s) looked at")


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--out", default="/root/film/auto")
    p.add_argument("--since-hours", type=float, default=0)
    main(p.parse_args())
