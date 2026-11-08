"""G6 spike probe: open the panel of one building of each given type on the econ save (time running), screenshot it,
and print the building record's first 0x100 bytes as int16s. Not a smoke.
  CRUSADER_CONTAINER=g6-bp python3 tools/probes/g6_bpanel.py woodcutter hovel ..."""
import os, struct, sys, time
assert os.environ.get("CRUSADER_CONTAINER", "").startswith("g6-")
sys.path[:0] = ["tools", "bridge"]
import real_smoke as rs
import econ_smoke as es
g = rs.g
game = rs.ui_game("econ-food-rate-real", sdk_level=6, tick_budget=10 ** 7)
p = game.pid
g.advance(50, pid=p)
view = rs._View(p)
rs.ui_clock(game, True)
for kind in sys.argv[1:]:
    b = [b for b in g.buildings(p, g.Terrain(p), game.bt_names) if b["owner"] == 1 and b["type"] == kind][-1]
    ok = es._open(game, view, b)
    time.sleep(1)
    print(kind, b, "open", ok, "panel", g.i32(p, rs.PANEL), "shot", rs._ui_shot(f"g6bp-{kind}"), flush=True)
    rec = g.read_bytes(p, g.BUILDINGS_BASE + b["id"] * g.BUILDING_SIZE, 0x300)
    print(kind, "rec", {hex(i): v for i, v in enumerate(struct.unpack("<384h", rec)) if v}, flush=True)
    rs._press(500, 300, 3)
rs.ui_clock(game, False)
os.system(f"docker rm -f {g.CONTAINER} >/dev/null 2>&1")
