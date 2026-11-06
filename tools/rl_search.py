"""Learning experiment (goal ladder-and-learning): tune tools/rl_bot.py's parameters on one skirmish rung with a simple
evolution strategy, every episode on a TRAINING seed (never rl_env.TEST_SEEDS = 1..100) and scored by the verifier's own
score() on the signed log with that episode's seed; then play the initial (DEFAULTS) and the final parameters on the same
held-out TEST_SEEDS.
  python3 tools/rl_search.py search --task T --out DIR [--gens 13 --pop 8 --seeds-per-gen 2 --workers 3]
  python3 tools/rl_search.py eval --task T --out DIR [--n 20 --workers 3]
Writes DIR/episodes.jsonl (one row per training episode: gen, cand, seed, params, reward, won, wall) and DIR/state.json
(mean and step size after each generation); eval writes DIR/eval.jsonl (which: initial|best, seed, reward)."""
import argparse
import json
import os
import random
import subprocess
import sys
import tempfile
import time
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import real_smoke as rs  # noqa: E402
import rl_bot  # noqa: E402
from rl_env import TEST_SEEDS  # noqa: E402

sys.path.insert(0, str(rs.ROOT / "verifier"))
from score import score  # noqa: E402

KEYS = list(rl_bot.PARAMS)


def to_unit(p):
    return [(p[k] - lo) / (hi - lo) for k, (lo, hi, _) in rl_bot.PARAMS.items()]


def from_unit(x):
    return rl_bot.clamp({k: lo + min(1, max(0, v)) * (hi - lo) for v, (k, (lo, hi, _)) in zip(x, rl_bot.PARAMS.items())})


def episode(task, params, seed, side):
    """One full game of rl_bot with these params on this seed in its own sidecar; the verifier's reward."""
    exp = json.loads((rs.task_dir(task) / "tests/expected.json").read_text())
    t0 = time.time()
    for attempt in range(2):  # a sidecar that fails to start is retried once
        try:
            rs.SIDE = side
            os.environ["BENCH_SIDE"] = side
            rs.fresh_bridge(exp["scenario"], seed=seed)
            r = subprocess.run([sys.executable, str(rs.ROOT / "tools/rl_bot.py")], capture_output=True, text=True, timeout=1800,
                               env={"PYTHONPATH": str(rs.ROOT / "sdk"), "CRUSADER_URL": rs.URL, "BOT_PARAMS": json.dumps(params)})
            rs.finish_run()
            log = rs.side_log()
            break
        except Exception as e:  # noqa: BLE001
            err = repr(e)
            subprocess.run(["docker", "rm", "-f", side], capture_output=True)
    else:
        return {"seed": seed, "params": params, "reward": None, "error": err, "wall": round(time.time() - t0)}
    subprocess.run(["docker", "rm", "-f", side], capture_output=True)
    with tempfile.NamedTemporaryFile("w", suffix=".jsonl") as f:
        f.write("".join(json.dumps(e, sort_keys=True) + "\n" for e in log))
        f.flush()
        out = score({**exp, "seed": seed}, f.name, b"smoke-key")
    killed = sum(1 for e in log if e.get("kind") == "event" and e.get("type") == "enemy_lord_died")
    return {"seed": seed, "params": params, "reward": out["reward"], "won": out.get("won"), "lords_killed": killed, "bot_rc": r.returncode,
            "wall": round(time.time() - t0)}


def _job(args):
    return episode(*args)


def run_many(task, jobs, workers):
    """Each episode in its own process (real_smoke keeps the sidecar's name and URL in module globals)."""
    with ProcessPoolExecutor(workers) as pool:
        pre = os.environ.get("RL_SIDE", "rls")  # a second search or probe at the same time needs its own prefix
        return list(pool.map(_job, [(task, p, s, f"{pre}-{i}") for i, (p, s) in enumerate(jobs)]))


def search(a):
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    rng = random.Random(a.rng)
    st_path = out / "state.json"
    start = rl_bot.clamp({**rl_bot.DEFAULTS, **json.loads(a.start)})
    st = json.loads(st_path.read_text()) if st_path.exists() else {"gen": 0, "mean": to_unit(start), "sigma": 0.15}
    while st["gen"] < a.gens:
        seeds = [rng.randrange(1000, 2**31) for _ in range(a.seeds_per_gen)]
        assert not set(seeds) & set(TEST_SEEDS)
        cands = [st["mean"]] + [[m + st["sigma"] * rng.gauss(0, 1) for m in st["mean"]] for _ in range(a.pop - 1)]
        params = [from_unit(c) for c in cands]
        jobs = [(p, s) for p in params for s in seeds]
        res = run_many(a.task, jobs, a.workers)
        with open(out / "episodes.jsonl", "a") as f:
            for i, r in enumerate(res):
                f.write(json.dumps({"gen": st["gen"], "cand": i // len(seeds), **r}) + "\n")
        # --shaped (missions with several enemy lords, where nearly every game is lost): a loss still earns 0.25 per
        # enemy lord killed, so the search has a slope to climb; admission and eval use the real reward only
        val = lambda r: (r["reward"] or 0) or (0.25 * r.get("lords_killed", 0) if a.shaped else 0)
        fit = [sum(val(r) for r in res[i * len(seeds):(i + 1) * len(seeds)]) / len(seeds) for i in range(len(params))]
        # elite = the best quarter, but only candidates that scored: zero-score ties are arbitrary and would drag the
        # mean into losing settings (seen in the first run, 2026-11-05); no scorer keeps the mean where it is
        elite = [i for i in sorted(range(len(params)), key=lambda i: -fit[i])[:max(2, a.pop // 4)] if fit[i] > 0]
        if elite:
            st["mean"] = [sum(to_unit(params[i])[k] for i in elite) / len(elite) for k in range(len(KEYS))]
        st["sigma"] = max(0.05, st["sigma"] * 0.9)
        st["gen"] += 1
        st["best_fit"], st["mean_params"] = max(fit), from_unit(st["mean"])
        st_path.write_text(json.dumps(st, indent=1) + "\n")
        print(f"gen {st['gen']}: fitness {[round(x, 2) for x in fit]} -> mean {st['mean_params']}", flush=True)


def evaluate(a):
    out = Path(a.out)
    st = json.loads((out / "state.json").read_text())
    seeds = list(TEST_SEEDS)[:a.n]
    jobs = [(rl_bot.clamp(rl_bot.DEFAULTS), s) for s in seeds] + [(from_unit(st["mean"]), s) for s in seeds]
    res = run_many(a.task, jobs, a.workers)
    with open(out / "eval.jsonl", "w") as f:
        for i, r in enumerate(res):
            f.write(json.dumps({"which": "initial" if i < len(seeds) else "best", **r}) + "\n")
    print(f"EVAL wrote {len(res)} rows", flush=True)


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=["search", "eval", "one", "try"])
    ap.add_argument("--params", action="append", default=[], help="try: a JSON dict of params (repeatable)")
    ap.add_argument("--task", required=True)
    ap.add_argument("--out", default="/root/rl/search")
    ap.add_argument("--gens", type=int, default=13)
    ap.add_argument("--pop", type=int, default=8)
    ap.add_argument("--seeds-per-gen", type=int, default=2)
    ap.add_argument("--workers", type=int, default=3)
    ap.add_argument("--rng", type=int, default=20261105)
    ap.add_argument("--shaped", action="store_true", help="search: losses earn 0.25 per enemy lord killed")
    ap.add_argument("--start", default="{}", help="search: JSON params to start from (missing ones take DEFAULTS)")
    ap.add_argument("--n", type=int, default=20)
    ap.add_argument("--seed", type=int, default=1)
    a = ap.parse_args()
    if a.cmd == "try":  # several parameter sets on one seed, a.workers at a time (bot design probes)
        ps = [rl_bot.clamp(json.loads(x)) for x in a.params]
        for p, r in zip(ps, run_many(a.task, [(p, a.seed) for p in ps], a.workers)):
            print("TRY", json.dumps({k: v for k, v in p.items() if v != rl_bot.DEFAULTS[k]}), "->", r["reward"], "won", r.get("won"),
                  "lords_killed", r.get("lords_killed"),
                  r.get("error", ""), flush=True)
    elif a.cmd == "one":  # one default-parameter episode, printed (smoke)
        print("ONE", episode(a.task, rl_bot.clamp(rl_bot.DEFAULTS), a.seed, "rls-one"))
    else:
        {"search": search, "eval": evaluate}[a.cmd](a)
