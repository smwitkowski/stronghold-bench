"""Scratch: ticks per second of the real game running free (no bench-bridge pause, no one-tick-per-frame cap, every
frame drawn) at several game-speed settings. python3 tools/rt_speed.py [TASK]"""
import os
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import real_smoke as rs  # noqa: E402
g = rs.g

os.environ["BENCH_DRAW_EVERY"] = "1"
rs.SIDE = "rt-speed"
sdk = rs.fresh_bridge(sys.argv[1] if len(sys.argv) > 1 else "trail-1")
pid = g.game_pid()
with open(f"/proc/{pid}/mem", "r+b") as mem:  # the game's own ticks-due store: mov [0x01FE7DC0], eax
    mem.seek(0x0057C33C)
    mem.write(bytes.fromhex("a3c07dfe01"))
target = g.target_address(pid)
for speed in (20, 30, 40, 50, 60, 90):
    g.write_i32(pid, g.SPEED, speed)
    t = g.i32(pid, g.TICK)
    g.write_i32(pid, target, t + 10**8)
    time.sleep(2)  # settle
    t0, w0 = g.i32(pid, g.TICK), time.time()
    time.sleep(10)
    t1, w1 = g.i32(pid, g.TICK), time.time()
    tps = (t1 - t0) / (w1 - w0)
    print(f"speed {speed}: {tps:.1f} ticks/s -> 24 months (19200 ticks) in {19200 / tps / 60:.1f} min", flush=True)
g.write_i32(pid, target, g.i32(pid, g.TICK))
import subprocess  # noqa: E402
subprocess.run(["docker", "rm", "-f", rs.SIDE], capture_output=True)
