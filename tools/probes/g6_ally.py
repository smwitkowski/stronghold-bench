"""G6 spike probe: trail-3 without drawing; every month try the UI's attack order (113, 0, 3, 2, 1, 1) and log
Richard's strength vs his personality threshold, his order fields and any goods request he made of us. Not a smoke.
  CRUSADER_CONTAINER=g6-ally python3 tools/probes/g6_ally.py MONTHS [order|none]"""
import json, os, sys
assert os.environ.get("CRUSADER_CONTAINER", "").startswith("g6-")
sys.path[:0] = ["tools", "bridge"]
import real_smoke as rs
g = rs.g
S = 0x39F4
months, mode = int(sys.argv[1]), sys.argv[2]
rs.cold_container()
game = g.Game(json.loads((rs.ROOT / "bridge/scenarios/trail-3-v3.json").read_text()), seed=1)
p = game.pid
r = lambda a, pl: g.i32(p, a + pl * S)
h = lambda a: g.i32(p, a) & 0xFFFF
TABLE = 0x23FC8E8
for m in range(months):
    ch = r(0x115E0F8, 2)
    thr = g.i32(p, TABLE + (ch - 1) * 0x2A4 + 0x1FC) if ch else None
    req = [(R, h(0x115F61C + (1 * 0x1CFA + R) * 2), h(0x115F630 + (1 * 0x1CFA + R) * 2)) for R in range(1, 5)]
    print(m, "char", ch, "str", r(0x115EEE8, 2), "nonfight", r(0x115E9A0, 2), "thr", thr, "busy", r(0x115F618, 2),
          "order", r(0x115F644, 2), r(0x115F648, 2), r(0x115F6DC, 2), "req_of_us", [q for q in req if q[1]],
          "us_busy", r(0x115F618, 1), flush=True)
    if mode == "order" and r(0x115F644, 2) == 0:
        g.queue_command(113, 0, 3, 2, 1, 1, 0, pid=p)
    g.advance(800, pid=p)
os.system(f"docker rm -f {g.CONTAINER} >/dev/null 2>&1")
