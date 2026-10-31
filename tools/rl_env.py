"""Prototype RL adapter for the paused real tasks: a Gymnasium-shaped reset/step over one bridge sidecar.

  env = CrusaderEnv("econ-food-rate-real", side="rl-0")
  obs, info = env.reset()                     # a fresh game container (about 30 s), the save loaded, a random seed
  obs, reward, terminated, truncated, info = env.step([("set_tax", {"level": 0})], ticks=800)

An action is a list of (command, args) game calls followed by `ticks` of game time. `reward` is the benchmark score,
paid once at the end by the verifier itself (signed log, pins, seed, completeness). info["shaped"]["reward"] is the
partial training reward (tools/shaping.py): over a whole episode it adds up to the same score, but pays it as the game
goes. A trainer uses one or the other, never both. info["events"] holds this step's new events, info["months"] every
month record so far. One episode = one container.

Seeds: reset() draws a training seed at random; TEST_SEEDS are held out for evaluation (reset(seed=s) for those).
Only seed 1 is calibrated (nop/naive/oracle), so scores on other seeds have no reference yet.

Throughput: python3 tools/rl_env.py bench --task econ-food-rate-real --episodes 4 --workers 2
(runs nop episodes, advance-only, so it measures the environment, not a policy)."""
import argparse
import json
import os
import random
import subprocess
import tempfile
import sys
import time
from multiprocessing import Pool
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import real_smoke as rs  # noqa: E402
import shaping  # noqa: E402

sys.path.insert(0, str(rs.ROOT / "verifier"))
from score import score  # noqa: E402

TEST_SEEDS = range(1, 101)  # held out: never drawn by reset(); 1 is the benchmark's own seed


class CrusaderEnv:
    def __init__(self, task, side="rl"):
        self.task, self.side = task, side
        self.exp = json.loads((rs.task_dir(task) / "tests/expected.json").read_text())
        self.sdk = None

    def reset(self, seed=None):
        self.close()
        rs.SIDE = self.side
        self.seed = seed if seed is not None else random.randrange(1000, 2**31)
        self.sdk = rs.fresh_bridge(self.exp["scenario"], seed=self.seed)
        s = self.sdk.state()
        self.start = {"tick_budget": s["tick"] + s["ticks_left"]}
        self._events, self._since, self._phi, self._done = [], 0, 0.0, False
        return s, {"months": [], "tick": s["tick"], "seed": self.seed}

    def step(self, calls, ticks=800):
        if self._done:
            raise RuntimeError("episode over: call reset()")
        errors = []
        for cmd, args in calls:
            try:
                self.sdk._call(cmd, **args)
            except Exception as e:  # noqa: BLE001  (a refused command is part of the observation, not a crash)
                errors.append(f"{cmd}: {e}")
        s = self.sdk.state()
        tick0 = s["tick"]
        if s["ticks_left"] > 0 and not s["game_over"]:
            self.sdk.advance(min(ticks, s["ticks_left"]))
            s = self.sdk.state()
        done = s["ticks_left"] <= 0 or bool(s["game_over"])
        if done:
            reward, new = self._final_reward()
        else:
            reward, new = 0.0, self.sdk.events(since=self._since)
        if new:
            self._since = max(e["seq"] for e in new) + 1
        self._events += new
        phi = 0.0 if done else shaping.potential(self.exp, self.start, self._events)  # the last step pays the score instead
        bonus, self._phi, self._done = phi - self._phi, phi, done
        months = [e for e in self._events if e["type"] == "month_end"]
        return s, reward, done, False, {"months": months, "events": new, "errors": errors, "elapsed_ticks": s["tick"] - tick0,
                                        "shaped": {"reward": reward + bonus, "bonus": bonus, "potential": phi}}

    def _final_reward(self):
        """The verifier's own score of the signed log (chain, pins, this episode's seed, a complete run), and the events
        the run-out added that this env has not seen yet."""
        rs.SIDE = self.side
        rs.finish_run()
        log = rs.side_log()
        with tempfile.NamedTemporaryFile("w", suffix=".jsonl") as f:
            f.write("".join(json.dumps(e, sort_keys=True) + "\n" for e in log))
            f.flush()
            out = score({**self.exp, "seed": self.seed}, f.name, b"smoke-key")
        self.start = log[0]
        new = [{k: v for k, v in e.items() if k not in ("prev", "mac", "kind")} for e in log
               if e["kind"] == "event" and e["seq"] >= self._since]
        return out["reward"], new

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
    done, reward, shaped = False, 0.0, 0.0
    while not done:
        _, reward, done, _, info = env.step([], ticks=3000)
        shaped += info["shaped"]["reward"]
    env.close()
    assert abs(shaped - reward) < 1e-6, (shaped, reward)  # the partial rewards add up to the score
    return {"episode": i, "seed": env.seed, "reset_s": round(t_reset, 1), "total_s": round(time.time() - t0, 1), "reward": reward,
            "shaped_total": round(shaped, 4)}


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
