"""G6 spike probe: load trail-3 (ui game, every frame drawn), run a few seconds in real time, screenshot; then click
the given pixels one by one and screenshot after each. Not a smoke.
  CRUSADER_CONTAINER=g6-look python3 tools/probes/g6_look.py NAME [x,y ...]"""
import os, sys, time
assert os.environ.get("CRUSADER_CONTAINER", "").startswith("g6-")
sys.path[:0] = ["tools", "bridge"]
import real_smoke as rs
g = rs.g
assert g.CONTAINER == os.environ["CRUSADER_CONTAINER"]
name = sys.argv[1]
game = rs.ui_game("trail-3-v3")
p = game.pid
g.advance(300, pid=p)
rs.ui_clock(game, True)
time.sleep(2)
print("shot", rs._ui_shot(f"{name}-0"), "panel", g.i32(p, 0x01FE7D20), flush=True)
n0, _ = g.ui_taps(p)
for i, xy in enumerate(sys.argv[2:], 1):
    x, y = map(int, xy.split(","))
    rs._press(x, y)
    time.sleep(1.5)
    print("shot", rs._ui_shot(f"{name}-{i}"), "panel", g.i32(p, 0x01FE7D20), flush=True)
_, taps = g.ui_taps(p, n0)
print("taps", [(t, hex(r)) for _, t, r in taps])
rs.ui_clock(game, False)
os.system(f"docker rm -f {g.CONTAINER} >/dev/null 2>&1")
