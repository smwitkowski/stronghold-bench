"""Drive a THROWAWAY game sidecar step by step (host side) to reach the next Crusader Trail mission and save its start.
How bench-trail2-v1 was made (2026-10-30): win trail-1 in a sidecar named trail-next with the reference bot
(tasks-dev/trail-1/solution/solve.py), then
  python3 tools/trail_unlock.py OUT nogameoverpause target:5000 wait:20 click:930,712 wait:8 click:828,640 wait:4 \
      target0 click:828,640 wait:15 info advance:251 info save:bench-trail2-v1
(nogameoverpause patches bench-bridge in that container's memory so the game runs its victory -> "Greatest Lord" stats
screen -> trail map with mission 2; target0 holds the new match on its first tick.) Never use it on a scored run.
STEP = click:X,Y | key:K | nogameoverpause | target:N | target0 | advance:N | wait:S | shot:NAME | info | save:NAME"""
import os
import subprocess
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "bridge"))
import real_game as g  # noqa: E402

out = Path(sys.argv[1])
g.CONTAINER = "trail-next"
os.environ["BENCH_CONTAINER_ID"] = subprocess.run(["docker", "inspect", "-f", "{{.Id}}", g.CONTAINER], capture_output=True,
                                                  text=True).stdout.strip()
pid = g.game_pid()


def shot(name):
    subprocess.run(["docker", "exec", g.CONTAINER, "import", "-window", "root", f"/tmp/{name}.png"], check=True)
    subprocess.run(["docker", "cp", f"{g.CONTAINER}:/tmp/{name}.png", str(out / f"{name}.png")], check=True)


def status():
    return f"menu {g.i32(pid, g.MENU)} paused {g.i32(pid, g.PAUSED)} gameOver {g.i32(pid, g.GAME_OVER)} tick {g.i32(pid, g.TICK)}"


for step in sys.argv[2:]:
    kind, _, arg = step.partition(":")
    if kind == "click":
        g.click(*map(int, arg.split(",")))
    elif kind == "key":
        g._xdo("key", arg)
    elif kind == "nogameoverpause":  # throwaway authoring container only: let the game run its own end screens
        import re
        pat = bytes.fromhex("833d00d5170100750c")
        with open(f"/proc/{pid}/maps") as maps, open(f"/proc/{pid}/mem", "r+b") as mem:
            for line in maps:
                m = re.match(r"([0-9a-f]+)-([0-9a-f]+) (\S+)", line)
                lo, hi, perm = int(m[1], 16), int(m[2], 16), m[3]
                if "x" not in perm or hi > 0x80000000 or hi - lo > 1 << 26:
                    continue
                try:
                    mem.seek(lo)
                    blob = mem.read(hi - lo)
                except OSError:
                    continue
                i = blob.find(pat)
                if i >= 0:
                    mem.seek(lo + i + 7)
                    mem.write(b"\x90\x90")
                    print("patched gameOver pause at", hex(lo + i + 7))
    elif kind == "target":
        g.write_i32(pid, g.target_address(pid), g.i32(pid, g.TICK) + int(arg))
    elif kind == "advance":
        g.advance(int(arg), pid)
    elif kind == "target0":
        g.write_i32(pid, g.target_address(pid), 0)
    elif kind == "info":
        print("mode", g.i32(pid, g.GAME_MODE), "date", g.i32(pid, g.MONTH), g.i32(pid, g.YEAR), "ai slots",
              [g.i32(pid, g.AI_SLOTS + 4 * i) for i in range(9)], "gameOver", g.i32(pid, g.GAME_OVER),
              "gold", g.i32(pid, g.STOCK + 4 * g.GOODS["gold"]))
    elif kind == "save":
        g.save_game(arg, pid)
        g.advance(1, pid)
        src = f"{g.SAVES_DIR}/{arg}.sav"
        g.wait_for(lambda: subprocess.run(["docker", "exec", g.CONTAINER, "test", "-s", src]).returncode == 0, 30, "save")
        time.sleep(2)
        subprocess.run(["docker", "cp", f"{g.CONTAINER}:{src}", str(out / f"{arg}.sav")], check=True)
    elif kind == "unpause":
        g.write_i32(pid, g.PAUSED, 0)
    elif kind == "wait":
        t0, last = time.time(), None
        while time.time() - t0 < float(arg):
            s = status()
            if s.split(" tick")[0] != last:
                print(round(time.time() - t0, 1), s, flush=True)
                last = s.split(" tick")[0]
            time.sleep(0.2)
    elif kind == "shot":
        shot(arg)
    print(step, "->", status(), flush=True)
