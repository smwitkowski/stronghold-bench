"""G6 spike probe: open the scribe Popularity page on trail-3 and dump player 1's record +0x2100..+0x2240 (int32) at the
screenshot moment. Not a smoke.  CRUSADER_CONTAINER=g6-pop python3 tools/probes/g6_pop.py NAME"""
import os, sys, time
assert os.environ.get("CRUSADER_CONTAINER", "").startswith("g6-")
sys.path[:0] = ["tools", "bridge"]
import real_smoke as rs
g = rs.g
name = sys.argv[1]
BASE = 0x0115F7EC  # player 1 record (lastMonthsIncomeTax +0x2154 = 0x01161940)
game = rs.ui_game("trail-3-v3")
p = game.pid
g.advance(300, pid=p)
rs.ui_clock(game, True)
for xy in ((900, 710), (454, 647)):
    rs._press(*xy)
    time.sleep(1.5)
rs.ui_clock(game, False)  # paused: the panel holds still while we read and shoot
g.write_i32(p, int(rs.re.findall(r"draw every at 0x([0-9A-F]+)", g._ucp_log(p))[-1], 16), 1)
print("shot", rs._ui_shot(name), "panel", g.i32(p, 0x01FE7D20))
print({hex(o): g.i32(p, BASE + o) for o in range(0x2100, 0x2240, 4) if g.i32(p, BASE + o)})
os.system(f"docker rm -f {g.CONTAINER} >/dev/null 2>&1")
