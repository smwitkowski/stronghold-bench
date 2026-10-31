"""Run the trail-1-rt solution bot in a fresh real-time bridge, end to end through finish(), and print the ending.
python3 tools/rt_bot.py NAME [STOP_S]   (one trial at a time: CPU load changes a real-time game)
STOP_S stops the bot after that many seconds, to exercise the run-out (the game plays on with no commands)."""
import subprocess
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import real_smoke as rs  # noqa: E402

rs.SIDE = sys.argv[1] if len(sys.argv) > 1 else "rt-bot"
rs.fresh_bridge("trail-1-rt")
w0 = time.time()
bot = subprocess.Popen([sys.executable, str(rs.ROOT / "tasks-dev/trail-1-rt/solution/solve.py")], text=True,
                       env={"PYTHONPATH": str(rs.ROOT / "sdk"), "CRUSADER_URL": rs.URL})
try:
    bot.wait(float(sys.argv[2]) if len(sys.argv) > 2 else None)
except subprocess.TimeoutExpired:
    bot.kill()
    bot.wait()
    print(f"bot stopped after {sys.argv[2]} s", flush=True)
rs.finish_run()
log = rs.side_log()
ev = [e for e in log if e.get("kind") == "event"]
months = [e for e in ev if e["type"] == "month_end"]
end = next((e for e in ev if e["type"] == "match_end"), None)
started = next(e for e in ev if e["type"] == "clock_started")
fast = next((e for e in ev if e["type"] == "runout_fast"), None)
print("months", [(m["month"], m["gold"], m["army"], m["enemy_army"], m.get("enemy_lord_hp")) for m in months[:30]])
print(f"RT-BOT {rs.SIDE}: bot rc {bot.returncode}; end {end and (end['result'], end['tick'])}; months {len(months)}; "
      f"wall {time.time() - w0:.0f} s; speed {started['speed']}; run-out fast after {fast and fast['months_real']} months; "
      f"end entry {[e for e in log if e['kind'] == 'end']}")
subprocess.run(["docker", "rm", "-f", rs.SIDE], capture_output=True)
