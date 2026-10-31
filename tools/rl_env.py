"""Prototype RL adapter for the paused real tasks: a Gymnasium-shaped reset/step over one bridge sidecar.

  env = CrusaderEnv("econ-food-rate-real", side="rl-0")
  obs, info = env.reset(seed=1)               # a fresh game container (about 30 s), the save loaded, the seed set
  obs, reward, terminated, truncated, info = env.step([("set_tax", {"level": 0})], ticks=800)

An action is a list of (command, args) game calls followed by `ticks` of game time. The reward is the task's own raw
metric, paid once at the end (the verifier's number, from the signed log); info["months"] holds every month record so
far for any shaping a trainer wants (kept apart from the benchmark metric on purpose). One episode = one container.

Throughput: python3 tools/rl_env.py bench --task econ-food-rate-real --episodes 4 --workers 2
(runs nop episodes, advance-only, so it measures the environment, not a policy)."""
import argparse
import json
import os
import subprocess
import sys
import time
from multiprocessing import Pool
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import real_smoke as rs  # noqa: E402

sys.path.insert(0, str(rs.ROOT / "verifier"))
from score import METRICS  # noqa: E402


class CrusaderEnv:
    def __init__(self, task, side="rl"):
        self.task, self.side = task, side
        self.exp = json.loads((rs.task_dir(task) / "tests/expected.json").read_text())
        self.sdk = None

    def reset(self, seed=None):
        self.close()
        rs.SIDE = self.side
        self.sdk = rs.fresh_bridge(self.exp["scenario"], seed=seed)
        s = self.sdk.state()
        return s, {"months": [], "tick": s["tick"]}

    def step(self, calls, ticks=800):
        errors = []
        for cmd, args in calls:
            try:
                self.sdk._call(cmd, **args)
            except Exception as e:  # noqa: BLE001  (a refused command is part of the observation, not a crash)
                errors.append(f"{cmd}: {e}")
        s = self.sdk.state()
        if s["ticks_left"] > 0 and not s["game_over"]:
            self.sdk.advance(min(ticks, s["ticks_left"]))
            s = self.sdk.state()
        months = [e for e in self.sdk.events() if e["type"] == "month_end"]
        done = s["ticks_left"] <= 0 or bool(s["game_over"])
        reward = self._final_reward() if done else 0.0
        return s, reward, done, False, {"months": months, "errors": errors}

    def _final_reward(self):
        rs.SIDE = self.side
        rs.finish_run()
        log = rs.side_log()
        months = [e for e in log if e["kind"] == "event" and e["type"] == "month_end"]
        firsts = {}
        for e in log:
            if e["kind"] == "event":
                firsts.setdefault(e["type"], e)
        raw, gate = METRICS[self.exp["metric"]](months, firsts, log[0], self.exp.get("params", {}))
        return max(0.0, raw) if gate else 0.0

    def close(self):
        if self.sdk is not None:
            subprocess.run(["docker", "rm", "-f", self.side], capture_output=True)
            self.sdk = None


def _episode(args):
    task, i = args
    env = CrusaderEnv(task, side=f"rl-{os.getpid()}")
    t0 = time.time()
    env.reset()
    t_reset = time.time() - t0
    done, reward = False, 0.0
    while not done:
        _, reward, done, _, _ = env.step([], ticks=3000)
    env.close()
    return {"episode": i, "reset_s": round(t_reset, 1), "total_s": round(time.time() - t0, 1), "reward": reward}


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=["bench"])
    ap.add_argument("--task", default="econ-food-rate-real")
    ap.add_argument("--episodes", type=int, default=4)
    ap.add_argument("--workers", type=int, default=1)
    a = ap.parse_args()
    t0 = time.time()
    with Pool(a.workers) as pool:
        eps = pool.map(_episode, [(a.task, i) for i in range(a.episodes)])
    wall = time.time() - t0
    for e in eps:
        print(e)
    print(f"RL-BENCH {a.task} workers {a.workers}: {a.episodes} episodes in {wall:.0f} s = {a.episodes * 3600 / wall:.0f} "
          f"episodes/hour; mean reset {sum(e['reset_s'] for e in eps) / len(eps):.0f} s")
