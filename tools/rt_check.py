"""Real-time mode check on trail-1-rt: the clock starts on the first call and runs at about the game speed, month ends
land on exact 800-tick boundaries, advance() only waits, and the trail-1 reference bot plays in real time.
python3 tools/rt_check.py NAME   prints RT-CHECK ... and the bot's result (run twice to see the drift)"""
import json
import subprocess
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import real_smoke as rs  # noqa: E402
g = rs.g

rs.SIDE = sys.argv[1] if len(sys.argv) > 1 else "rt-check"
sdk = rs.fresh_bridge("trail-1-rt")
time.sleep(5)
idle = sdk.state()["tick"]  # the first call: the clock starts now
w0 = time.time()
time.sleep(5)
t5 = sdk.state()["tick"]
r = sdk.advance(400)
waited = time.time() - w0
tps = r["tick"] / waited
bot = subprocess.run([sys.executable, str(rs.ROOT / "tasks-dev/trail-1/solution/naive.py")], capture_output=True, text=True,
                     env={"PYTHONPATH": str(rs.ROOT / "sdk"), "CRUSADER_URL": rs.URL})
bot_done = time.time() - w0
rs.finish_run()
total = time.time() - w0
log = rs.side_log()
months = [e for e in log if e.get("type") == "month_end"]
end = next((e for e in log if e.get("type") == "match_end"), None)
started = next((e for e in log if e.get("type") == "clock_started"), None)
subprocess.run(["docker", "rm", "-f", rs.SIDE], capture_output=True)
checks = [("clock waits for the first call", idle == 0), ("clock started event", bool(started)),
          ("runs on its own (5 s)", 100 <= t5 <= 300), ("about game speed", 30 <= tps <= 45),
          ("month ends on exact boundaries", [m["tick"] for m in months] == [800 * k for k in range(1, len(months) + 1)])]
print(f"tick after 5 s {t5}, after advance(400) {r['tick']} at {waited:.1f} s = {tps:.1f} ticks/s; bot rc {bot.returncode} "
      f"done at {bot_done:.0f} s; run over at {total:.0f} s; months {len(months)}; end {end and (end['result'], end['tick'])}")
print("RT-CHECK", "PASS" if all(v for _, v in checks) else "FAIL", "; ".join(f"{n}: {'ok' if v else 'FAIL'}" for n, v in checks))
Path(f"/root/probe/{rs.SIDE}.json").write_text(json.dumps({"end": end, "months": [(m["tick"], m["gold"], m["army"]) for m in months]}))
