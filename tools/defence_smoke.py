"""G5 castle-defence smokes (sdk_level 5; docs/re-findings-defences.md), run through tools/real_smoke.py:

  python3 tools/real_smoke.py gate | moat | walls5 | pitch-fire | oil | kpit | dogs | waterpot | mounted | tunnel-why
  python3 tools/real_smoke.py def-refuse | def5 --replay
  python3 tools/real_smoke.py uitap --action <one of DEF_UITAPS>

Each prints `<NAME> PASS|FAIL` and compares against a counterfactual run (same save, same seed, without the thing).
"""
import json
import os
import struct
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor

if len(sys.argv) > 3 and sys.argv[1] == "_one":  # a child run: its own container, named before the modules read it
    os.environ["CRUSADER_CONTAINER"] = sys.argv[3]
import real_smoke as rs
import real_game as g
import econ_smoke as es

SKIRMISH, PIG = "skirmish-ai-real-v5", "skirmish-pig-real-v2"
CASTLE, TOWN = (148, 748), (257, 748)
GATES_PAGE, MILITARY_PAGE = (566, 708), (603, 668)
# castle menu icons at 1024x768 (mapper scan + screenshots): (tab, page, icon, second icon)
ICONS = {"gatehouse": (CASTLE, GATES_PAGE, (215, 690), (186, 688)), "gatehouse_turned": (CASTLE, GATES_PAGE, (215, 690), (305, 688)),
         "large_gatehouse": (CASTLE, GATES_PAGE, (290, 690), (186, 688)),
         "large_gatehouse_turned": (CASTLE, GATES_PAGE, (290, 690), (305, 688)),
         "drawbridge": (CASTLE, GATES_PAGE, (382, 690), None), "dog_cage": (CASTLE, GATES_PAGE, (458, 690), None),
         "pitch_ditch": (CASTLE, GATES_PAGE, (520, 675), None), "killing_pit": (CASTLE, GATES_PAGE, (514, 705), None),
         "brazier": (CASTLE, GATES_PAGE, (567, 690), None), "moat": (CASTLE, GATES_PAGE, (603, 668), None),
         "unmoat": (CASTLE, GATES_PAGE, (603, 706), None),
         "oil_smelter": (CASTLE, MILITARY_PAGE, (590, 700), None), "mangonel": (CASTLE, MILITARY_PAGE, (316, 690), None),
         "ballista": (CASTLE, MILITARY_PAGE, (370, 690), None),
         "wall": (CASTLE, None, (250, 690), None), "low_wall": (CASTLE, None, (195, 690), None),
         "crenel": (CASTLE, None, (316, 690), None), "water_pot": (TOWN, None, (560, 705), None)}


def _game(scen, seed=1, name=None, **extra):
    """The bridge's Game at sdk_level 5 on its own cold container (host side)."""
    if name:  # real_game reads the name at import (its clicks and pid lookups), so set it there too
        os.environ["CRUSADER_CONTAINER"] = rs.CONTAINER = g.CONTAINER = name
    return rs._host_game(scen, seed=seed, sdk_level=5, **extra)


def _ui_game(scen=SKIRMISH):
    return rs.ui_game(scen, sdk_level=5, tick_budget=10 ** 7)


def _supply(game, gold=20000, buy=(("iron", 6), ("pitch", 20), ("stone", 24), ("wood", 10)), stockpiles=4):
    """Setup (both arms): gold (not kept in stores, so a write lasts), extra stockpiles, then goods bought with the raw
    market command (lots of 5; a stock write would be undone by the game's recount)."""
    p = game.pid
    g.ui_write(g.STOCK + 4 * g.GOODS["gold"], gold, pid=p)
    g.advance(5, pid=p)
    for _ in range(stockpiles):
        sp = es._own(game, "stockpile")[-1]
        s0 = game.find_sites("stockpile", 1, [sp["x"], sp["y"]])[0]
        game.build("stockpile", s0["x"], s0["y"])
        g.advance(5, pid=p)
    for good, lots in buy:
        for _ in range(lots):
            g.queue_command(g.BUY_OR_SELL, 0, g.GOODS[good], pid=p)
        g.advance(5, pid=p)
    g.advance(20, pid=p)


def _menu(icons):
    tab, page, icon, icon2 = icons
    if tab:
        rs._press(*tab)
    if page:
        rs._press(*page)
    rs._press(*icon)
    if icon2:
        rs._press(*icon2)


def _ui_click(game, view, icons, tile, dy=0, types=None):
    """Select an icon (and its second-page icon), then click the map at tile (x, y) (+dy pixels); the UI's queued tuples."""
    p = game.pid
    view.center(*tile)
    n0, _ = g.ui_taps(p)
    rs.ui_clock(game, True)
    time.sleep(0.3)
    _menu(icons)
    x, y = view.px(*tile)
    rs._xdo("mousemove", x, y + dy, "sleep", 0.6, "mousedown", 1, "sleep", 0.3, "mouseup", 1, "sleep", 1.0)
    rs._press(400, 300, 3)
    rs.ui_clock(game, False)
    return es._taps(p, n0, types)


def _ui_drag(game, view, icons, a, b, dy=0, types=None, shot=None):
    p = game.pid
    view.center((a[0] + b[0]) // 2, (a[1] + b[1]) // 2)
    n0, _ = g.ui_taps(p)
    rs.ui_clock(game, True)
    time.sleep(0.3)
    _menu(icons)
    ax, ay = view.px(*a)
    bx, by = view.px(*b)
    rs._xdo("mousemove", ax, ay + dy, "sleep", 0.5, "mousedown", 1, "sleep", 0.4, "mousemove", (ax + bx) // 2, (ay + by) // 2 + dy,
            "sleep", 0.3, "mousemove", bx, by + dy, "sleep", 0.6)
    if shot:
        rs._ui_shot(shot)
    rs._xdo("mouseup", 1, "sleep", 1.0)
    rs._press(400, 300, 3)
    rs.ui_clock(game, False)
    return es._taps(p, n0, types)


def _free_line(p, near, n=5, avoid=()):
    """A horizontal run of n free tiles (free neighbours too) near `near`, scanning south first."""
    t = g.Terrain(p)
    ok = lambda x, y: (t.tile(x, y) is not None and t.free(t.tile(x, y)) and (x, y) not in avoid)
    for dy in range(0, 40):
        for dx in sorted(range(-20, 21), key=abs):
            x, y = near[0] + dx, near[1] + dy
            if all(ok(x + k, y + e) for k in range(-1, n + 1) for e in (-1, 0, 1)):
                return (x, y), (x + n - 1, y)
    raise RuntimeError(f"no free line near {near}")


def _logic(p, x, y):
    t = g.Terrain(p)
    return t.logic[t.tile(x, y)]


# ---- UI taps: buildings (a click; for gatehouses an icon on a second page) and wall drags
def _uitap_building(game, view, name, near):
    """Place `name` from its icon(s) at a free site near `near`, then demolish it and place the same through the SDK's
    build() at that tile. (UI tuple, SDK tuple, note)."""
    p = game.pid
    n = g.BUILDINGS[name][1]
    es._draw(p, 1000)
    site = game.find_sites(name, 1, near)[0]
    es._draw(p, 1)
    ui = []
    for dx, dy in ((0, 0), (-1, 0), (0, -1), (1, 0), (0, 1)):  # the hovered tile anchors the footprint
        ui = _ui_click(game, view, ICONS[name], (site["x"] + n // 2 + dx, site["y"] + n // 2 + dy), types={g.PLACE_BUILDING})
        if ui:
            break
    if len(ui) != 1:
        return ui, [], f"the UI queued {ui}"
    x, y = ui[0][1], ui[0][2]
    g.advance(5, pid=p)
    bid, bt, owner, uid = es._bt_at(p, x + n // 2, y + n // 2)
    g.demolish(bid, uid, p)
    g.advance(5, pid=p)
    st, _ = rs.sdk_tap(game, lambda: game.build(name, x, y))
    st = [tuple(t) for t in st if t[0] == g.PLACE_BUILDING]
    g.advance(5, pid=p)
    _, bt2, owner2, _ = es._bt_at(p, x + n // 2, y + n // 2)
    return ui, st, f"UI {name} BT {bt} owner {owner}; SDK's BT {bt2} owner {owner2}"


def _same_building(ui, st, note):
    bts = [w.split()[0] for w in note.split("BT ")[1:]]
    return len(ui) == len(st) == 1 and tuple(ui[0]) == tuple(st[0]) and len(bts) == 2 and bts[0] == bts[1] != "0"


def uitap_buildings(names):
    game = _ui_game()
    p = game.pid
    _supply(game)
    view = rs._View(p)
    keep = es._keep(p)
    out = []
    for k, name in enumerate(names):
        ui, st, note = _uitap_building(game, view, name, [keep["x"] - 16 + 9 * (k % 4), keep["y"] + 24 + 9 * (k // 4)])
        out.append((name, _same_building(ui, st, note), ui, st, note))
    return game, out


def uitap_drawbridge():
    """A drawbridge against a gatehouse's gate side (find_sites gives a spot the game accepts), as for any building."""
    game = _ui_game()
    p = game.pid
    _supply(game)
    view = rs._View(p)
    keep = es._keep(p)
    gh = _built(game, "gatehouse", [keep["x"], keep["y"] + 26], ticks=400)
    gx, gy = gh["x"], gh["y"]
    # hover the gate's fronts with the drawbridge selected until the UI's own check (0x4FA2D0) says yes (fail flag
    # 0x01FE7B3C clear, side value 0x01FE7B48 one of 0/2/4/6), then click there
    ui, hover = [], None
    view.center(gx + 2, gy + 2)
    rs.ui_clock(game, True)
    time.sleep(0.4)
    _menu(ICONS["drawbridge"])
    for dy in list(range(4, 10)) + list(range(-5, 0)):
        for dx in range(-1, 6):
            x, y = view.px(gx + dx, gy + dy)
            rs._xdo("mousemove", x, y, "sleep", 0.15)
            if g.i32(p, 0x01FE7B3C) == 0 and g.i32(p, 0x01FE7B48) in (0, 2, 4, 6):
                hover = (dx, dy, g.i32(p, 0x01FE7B48))
                break
        if hover:
            break
    n0, _ = g.ui_taps(p)
    if hover:
        rs._xdo("mousedown", 1, "sleep", 0.3, "mouseup", 1, "sleep", 1.0)
        ui = es._taps(p, n0, {g.PLACE_BUILDING})
    rs._press(400, 300, 3)
    rs.ui_clock(game, False)
    if len(ui) != 1:
        return [("drawbridge", False, ui, [], f"gatehouse at {(gx, gy)}; the UI queued {ui}")]
    x, y = ui[0][1], ui[0][2]
    g.advance(5, pid=p)
    bid, bt, owner, uid = es._bt_at(p, x + 2, y + 2)
    g.demolish(bid, uid, p)
    g.advance(5, pid=p)
    st, _ = rs.sdk_tap(game, lambda: game.build("drawbridge", x, y))
    st = [tuple(t) for t in st if t[0] == g.PLACE_BUILDING]
    g.advance(5, pid=p)
    _, bt2, owner2, _ = es._bt_at(p, x + 2, y + 2)
    note = f"UI drawbridge BT {bt} owner {owner}; SDK's BT {bt2} owner {owner2}; gatehouse at {(gx, gy)}, hovered {hover}"
    return [("drawbridge", _same_building(ui, st, note), ui, st, note)]


def uitap_walls(kinds):
    """Drag each wall kind in the UI (crenellations: over a stone wall laid first); then the SDK's build_wall on a fresh
    line (for crenellations: a second stone wall, the same span from its start). Same kind, same tile count, same
    allowance rule, the same wall bits on the map."""
    game = _ui_game()
    p = game.pid
    _supply(game)
    view = rs._View(p)
    keep = es._keep(p)
    out = []
    for k, kind in enumerate(kinds):
        a, b = _free_line(p, [keep["x"] - 6, keep["y"] + 28 + 10 * k])
        a2, b2 = _free_line(p, [a[0], a[1] + 5], avoid={(x, a[1] + e) for x in range(a[0] - 1, b[0] + 2) for e in (-1, 0, 1)})
        if kind == "crenel":
            game.build_wall(*a, *b, kind="wall")
            game.build_wall(*a2, *b2, kind="wall")
            g.advance(5, pid=p)
            for _ in range(5):  # a unit standing on a tile leaves it unbuilt: lay those again once it has moved on
                gaps = [(x, y) for (x0, y), x1 in ((a, b[0]), (a2, b2[0])) for x in range(x0, x1 + 1) if not _logic(p, x, y) & g.L_WALL]
                if not gaps:
                    break
                g.advance(50, pid=p)
                for x, y in gaps:
                    es._try(lambda: game.build_wall(x, y, x, y, kind="wall"))
                g.advance(5, pid=p)
        ui = []
        for dy in ((-12, -20, -30) if kind == "crenel" else (0, -6)):
            ui = _ui_drag(game, view, ICONS[kind], a, b, dy=dy, types={g.PLACE_WALL}, shot=f"g5-drag-{kind}{dy}")
            if ui:
                break
        g.advance(5, pid=p)
        if len(ui) != 1:
            out.append((kind, False, ui, [], "the UI queued no wall"))
            continue
        x1, y1, x2, y2 = ui[0][1:5]
        line = [(x, y1) for x in range(x1, x2 + 1)] if y1 == y2 else [(x1, y) for y in range(y1, y2 + 1)]
        built = [hex(_logic(p, x, y) & 0xB00) for x, y in line]  # wall, crenel and stairs bits (0x400000 alternates by tile)
        if kind == "crenel":  # the longest run of the second wall that is plain own wall now
            t = g.Terrain(p)
            okx = [x for x in range(a2[0], b2[0] + 1) if t.logic[t.tile(x, a2[1])] & g.L_WALL
                   and not t.logic[t.tile(x, a2[1])] & (g.L_STAIRS | g.L_CRENEL) and game._wall_owner(t.tile(x, a2[1])) == 1]
            runs, cur = [], []
            for x in okx:
                cur = cur + [x] if cur and x == cur[-1] + 1 else [x]
                runs.append(cur)
            run = max(runs, key=len) if runs else []
            if not run:
                out.append((kind, False, ui, [], f"second wall {a2}-{b2} tiles {[hex(t.logic[t.tile(x, a2[1])]) for x in range(a2[0], b2[0] + 1)]}"))
                continue
            s1, s2 = (run[0], a2[1]), (run[-1], a2[1])
        else:
            s1, s2 = (a2[0], a2[1]), (a2[0] + len(line) - 1, a2[1])
        half = 2 * game._stock()["stone"] - (1 if g.i32(p, g.HALF_STONE) else 0)
        st, _ = rs.sdk_tap(game, lambda: game.build_wall(*s1, *s2, kind=kind))
        st = [tuple(t) for t in st if t[0] == g.PLACE_WALL]
        g.advance(5, pid=p)
        built2 = [hex(_logic(p, x, s1[1]) & 0xB00) for x in range(s1[0], s2[0] + 1)]
        same_span = kind == "crenel" or abs(x2 - x1) + abs(y2 - y1) == abs(st[0][3] - st[0][1]) + abs(st[0][4] - st[0][2])
        ok = (len(st) == 1 and st[0][5] == ui[0][5] == g.G5_WALL_KINDS[kind] and st[0][6] == min(half, 250) and same_span
              and set(built) == set(built2))
        out.append((kind, ok, ui, st, f"UI line logic {built}; SDK line {(s1, s2)} logic {built2}; allowance rule min(2*stone, 250) = {min(half, 250)}"))
    return out


def uitap_pitch():
    """The pitch ditch: a drag in the UI queues PLACE_BUILDING (99, size 1) at every other tile of the line; the SDK's
    build('pitch_ditch') at a tile queues the same tuple."""
    game = _ui_game()
    p = game.pid
    _supply(game)
    view = rs._View(p)
    keep = es._keep(p)
    a, b = _free_line(p, [keep["x"] - 6, keep["y"] + 30])
    ui = _ui_drag(game, view, ICONS["pitch_ditch"], a, b, types={g.PLACE_BUILDING})
    g.advance(5, pid=p)
    if not ui:
        return [("pitch_ditch", False, ui, [], "the UI queued nothing")]
    a2, _ = _free_line(p, [a[0], a[1] + 5], avoid={(t[1], t[2]) for t in ui})
    st, _ = rs.sdk_tap(game, lambda: game.build("pitch_ditch", a2[0], a2[1]))
    st = [tuple(t) for t in st if t[0] == g.PLACE_BUILDING]
    g.advance(30, pid=p)
    key = lambda t: (t[0], *t[3:])
    ui_bits = [hex(_logic(p, t[1], t[2])) for t in ui]
    ok = len(st) == 1 and all(key(t) == key(st[0]) for t in ui) and _logic(p, *a2) == _logic(p, ui[0][1], ui[0][2])
    return [("pitch_ditch", bool(ok), ui, st, f"UI stamps at {[(t[1], t[2]) for t in ui]} logic {ui_bits}; SDK tile {a2} logic {hex(_logic(p, *a2))}")]


# ---- UI taps: panel buttons (gates, dogs) and the Delete tool
GATE_BTN = {"closed": (338, 730), "open": (391, 730)}  # gatehouse and drawbridge panels (portcullis down / up)
DOGS_BTN, DELETE_TOOL = (195, 700), (638, 718)


def _press_until(game, xy, n0, types=None, tries=3):
    """Press a button; a press can be missed under load, so wait for the UI's command in the ring and press again if none."""
    p = game.pid
    for _ in range(tries):
        rs._press(*xy)
        deadline = time.time() + 5
        while time.time() < deadline:
            got = [t for t in es._taps(p, n0) if t[0] != 15 and (types is None or t[0] in types)]
            if got:
                return got
            time.sleep(0.2)
    return []


def _built(game, name, near, ticks=500):
    p = game.pid
    s0 = game.find_sites(name, 1, near)[0]
    game.build(name, s0["x"], s0["y"])
    g.advance(ticks, pid=p)
    b = next(b for b in es._own(game, name) if (b["x"], b["y"]) == (s0["x"], s0["y"]))
    return b


def _gate_state(p, bid):
    """The gate's phase (+0x2A2): 0 open, 1 closing, 2 closed, 3 opening."""
    return es._byte(p, g.BUILDINGS_BASE + bid * g.BUILDING_SIZE + g.GATE_PHASE)


def uitap_set_gate():
    game = _ui_game()
    p = game.pid
    _supply(game)
    keep = es._keep(p)
    b = _built(game, "gatehouse", [keep["x"], keep["y"] + 26])
    view = rs._View(p)
    out = []
    for want in ("closed", "open"):
        rs.ui_clock(game, True)
        opened = es._open(game, view, b)
        n0, _ = g.ui_taps(p)
        ui = _press_until(game, GATE_BTN[want], n0, {g.SET_GATE})
        rs._press(400, 300, 3)
        rs.ui_clock(game, False)
        g.advance(300, pid=p)
        ui_state, ui_note = _gate_state(p, b["id"]), g.i32(p, g.LAST_GATE)
        g.ui_write(g.LAST_GATE, 0, pid=p)
        # the SDK makes the other change first, then this one, so the phase really moves under both
        game.set_gate(b["id"], want != "closed")
        g.advance(300, pid=p)
        st, _ = rs.sdk_tap(game, lambda: game.set_gate(b["id"], want == "open"))
        st = [tuple(t) for t in st if t[0] == g.SET_GATE]
        g.advance(300, pid=p)
        sdk_state, sdk_note = _gate_state(p, b["id"]), g.i32(p, g.LAST_GATE)
        ok = len(ui) == len(st) == 1 and ui[0][:4] == st[0][:4] and ui_state == sdk_state == (0 if want == "open" else 2) \
            and ui_note == sdk_note
        out.append((f"{want}", ok, ui, st, f"panel open {opened}; phase after the UI {g.GATE_PHASES.get(ui_state)} (note {ui_note}), "
                                           f"after the SDK {g.GATE_PHASES.get(sdk_state)} (note {sdk_note})"))
    return out


def uitap_release_dogs():
    game = _ui_game()
    p = game.pid
    _supply(game)
    keep = es._keep(p)
    cages = [_built(game, "dog_cage", [keep["x"] - 10 + 8 * k, keep["y"] + 24]) for k in range(2)]
    view = rs._View(p)
    dogs0 = len([u for u in g.units(p) if u["owner"] == 1])
    rs.ui_clock(game, True)
    opened = es._open(game, view, cages[0])
    n0, _ = g.ui_taps(p)
    ui = _press_until(game, DOGS_BTN, n0)
    rs._press(400, 300, 3)
    rs.ui_clock(game, False)
    g.advance(60, pid=p)
    dogs1 = len([u for u in g.units(p) if u["owner"] == 1])
    try:
        st, _ = rs.sdk_tap(game, lambda: game.release_dogs(cages[1]["id"]))
    except Exception as e:  # noqa: BLE001 (the SDK may not have it yet: the UI tuple still prints)
        st = [repr(e)]
    g.advance(60, pid=p)
    dogs2 = len([u for u in g.units(p) if u["owner"] == 1])
    key = lambda t: (t[0], *t[2:])  # p0 is the cage id
    ok = len(ui) == len(st) == 1 and key(ui[0]) == key(st[0]) and ui[0][1] == cages[0]["id"] and st[0][1] == cages[1]["id"] \
        and dogs1 > dogs0 and dogs2 > dogs1
    return [("release_dogs", ok, ui, st, f"panel open {opened}; own units {dogs0} -> after the UI {dogs1} -> after the SDK {dogs2}")]


def uitap_delete_wall():
    """The Delete tool on one of your wall tiles, a moat plan tile and a pitch tile (each laid by the SDK first)."""
    game = _ui_game()
    p = game.pid
    _supply(game)
    keep = es._keep(p)
    view = rs._View(p)
    out = []
    a, b = _free_line(p, [keep["x"] - 6, keep["y"] + 28], n=6)
    game.build_wall(*a, *b, kind="wall")
    a2, b2 = _free_line(p, [keep["x"] - 6, keep["y"] + 34], n=6, avoid={(x, a[1]) for x in range(a[0] - 1, b[0] + 2)})
    g.queue_command(21, a2[0], a2[1], 2, 0x40000000, 0, pid=p)  # a moat plan stamp, as the UI's drag queues
    g.queue_command(21, a2[0] + 4, a2[1], 2, 0x40000000, 0, pid=p)
    a3, _ = _free_line(p, [keep["x"] - 6, keep["y"] + 40], n=6, avoid={(x, y) for x in range(a2[0] - 2, a2[0] + 8) for y in range(a2[1] - 2, a2[1] + 3)})
    game.build("pitch_ditch", *a3)
    game.build("pitch_ditch", a3[0] + 4, a3[1])
    g.advance(20, pid=p)
    for what, tile, other in (("wall", a, (a[0] + 4, a[1])), ("moat", a2, (a2[0] + 4, a2[1])), ("pitch", a3, (a3[0] + 4, a3[1]))):
        before = hex(_logic(p, *tile))
        ui = []
        for dy in ((-30, -20, -40, 0) if what == "wall" else (0, -6)):
            ui = _ui_click(game, view, (None, None, DELETE_TOOL, None), tile, dy=dy)
            ui = [t for t in ui if t[0] != 15]
            if ui:
                break
        g.advance(5, pid=p)
        after = hex(_logic(p, *tile))
        try:
            st, _ = rs.sdk_tap(game, lambda: game.delete_wall(*other))
            st = [tuple(t) for t in st]
        except Exception as e:  # noqa: BLE001
            st = [repr(e)]
        g.advance(5, pid=p)
        ok = len(ui) == len(st) and len(ui) >= 1 and all(isinstance(t, tuple) for t in st) and \
            [(t[0], *t[3:]) for t in ui] == [(t[0], *t[3:]) for t in st]
        out.append((f"delete {what}", ok, ui, st, f"tile {tile} logic {before} -> {after}; SDK at {other} -> {hex(_logic(p, *other))}"))
    return out


def uitap_moat(unplan=False):
    """A moat drag in the UI (for unplan: the "don't dig" drag over a plan the SDK laid first); then the SDK's plan_moat
    with the UI's first and last stamp on a parallel line 4 rows south. Same stamps, shifted by the 4 rows."""
    game = _ui_game()
    p = game.pid
    _supply(game, buy=())
    keep = es._keep(p)
    view = rs._View(p)
    a, b = _free_line(p, [keep["x"] - 6, keep["y"] + 30], n=7)
    a2, b2 = (a[0], a[1] + 4), (b[0], b[1] + 4)
    if unplan:
        for line in ((a, b), (a2, b2)):
            game.plan_moat(*line[0], *line[1])
        g.advance(5, pid=p)
    ui = []
    for dy in (0, -6, 6):
        ui = _ui_drag(game, view, ICONS["unmoat" if unplan else "moat"], a, b, dy=dy, types={g.BRUSH})
        if ui:
            break
    g.advance(5, pid=p)
    ui_bits = [hex(_logic(p, x, a[1]) & g.L_MOAT_PLAN) for x in range(a[0], b[0] + 1)]
    if not ui:
        return [("unplan_moat" if unplan else "plan_moat", False, ui, [], "the UI queued nothing")]
    (x1, y1), (x2, y2) = ui[0][1:3], ui[-1][1:3]
    st, _ = rs.sdk_tap(game, lambda: game.plan_moat(x1, y1 + 4, x2, y2 + 4, dig=not unplan))
    st = [tuple(t) for t in st if t[0] == g.BRUSH]
    g.advance(5, pid=p)
    sdk_bits = [hex(_logic(p, x, a2[1]) & g.L_MOAT_PLAN) for x in range(a2[0], b2[0] + 1)]
    # the UI stamps wherever the mouse crosses a tile during the drag (every 2nd or 3rd tile, by the mouse's speed), so the
    # bar is: the same command fields on every stamp, from the same first to the same last tile, and the same plan on the map
    fields = lambda t: (t[0], *t[3:])
    ok = bool(st) and all(fields(t) == fields(st[0]) for t in ui + st) and (st[0][1], st[-1][1]) == (x1, x2) and ui_bits == sdk_bits
    return [("unplan_moat" if unplan else "plan_moat", ok, ui, st, f"plan bits UI line {ui_bits}, SDK line {sdk_bits}")]


# ---- UI taps: unit orders (select in the UI, click the target) and tower engines
CURSOR = 0x01FE7BE0  # the UI's click action under the mouse


WEAPON_OF = {22: "bows", 23: "crossbows", 24: "spears", 25: "pikes", 26: "maces"}
NAME_OF = {22: "archer", 23: "crossbowman", 24: "spearman", 25: "pikeman", 26: "maceman", 30: "engineer"}


def _army(game, want):
    """Setup through the SDK: an armory, barracks and engineers' guild by the keep, the weapons bought with the raw market
    command (they go to the armory), then recruit() as a player would. want = {unit type: count}; {type: [ids]}."""
    p = game.pid
    keep = es._keep(p)
    for _ in range(6):  # stone for the barracks (15) and wood
        g.queue_command(g.BUY_OR_SELL, 0, g.GOODS["stone"], pid=p)
    g.queue_command(g.BUY_OR_SELL, 0, g.GOODS["wood"], pid=p)
    g.advance(10, pid=p)
    have = {b["type"] for b in g.buildings(p, g.Terrain(p), game.bt_names) if b["owner"] == 1}
    need = (("armory", "barracks") if set(want) - {30} else ()) + (("engineers_guild",) if 30 in want else ())
    for name in need:
        if name not in have:
            s0 = next(s_ for d in ((8, -8), (-10, 8), (10, 10), (-10, -10), (0, 16)) for s_ in
                      game.find_sites(name, 1, [keep["x"] + d[0], keep["y"] + d[1]])[:1])
            game.build(name, s0["x"], s0["y"])
            g.advance(5, pid=p)
    g.advance(400, pid=p)
    for kind, n in want.items():
        if kind in WEAPON_OF:
            for good in (WEAPON_OF[kind], *(("leather_armor",) if kind == 23 else ())):
                for _ in range((n + 4) // 5):
                    g.queue_command(g.BUY_OR_SELL, 0, g.GOODS[good], pid=p)
    g.advance(20, pid=p)
    out = {}
    for kind, n in want.items():  # a recruit is the peasant's own unit (same id) with a new type
        before = {u["id"] for u in g.units(p) if u["owner"] == 1 and u["type"] == kind}
        game.recruit(NAME_OF[kind], n)
        g.advance(300, pid=p)
        out[kind] = [u["id"] for u in g.units(p) if u["owner"] == 1 and u["type"] == kind and u["id"] not in before]
    return out


def _recruit(game, kind, n, ticks=300):
    """Setup: raw recruits of `kind` (the game takes idle peasants and the weapons it has); their ids."""
    p = game.pid
    g.advance(400, pid=p)  # peasants reach the campfire some ticks after a load (G3a)
    before = {u["id"] for u in g.units(p)}
    for _ in range(n):
        g.queue_command(g.RECRUIT, kind, 0, pid=p)
    g.advance(ticks, pid=p)
    return [u["id"] for u in g.units(p) if u["owner"] == 1 and u["type"] == kind and u["id"] not in before]


def _ui_order(game, view, ids, tile, dys=(0, -8, -16, 8), want=None, dxs=(0,)):
    """Select `ids` with a mouse drag, hover `tile` (trying a few pixel offsets for a cursor other than plain move), click.
    Returns (UI tuples other than selection, [(dy, cursor)])."""
    p = game.pid
    u0 = next(u for u in g.units(p) if u["id"] == ids[0])
    n0, _ = g.ui_taps(p)
    rs.ui_clock(game, True)
    time.sleep(0.6)
    view.center(u0["x"], u0["y"])
    time.sleep(0.4)
    selected = rs._ui_select(game, p, ids, view)
    view.center(*tile)
    time.sleep(0.6)
    tx, ty = view.px(*tile)
    curs = []
    best = None
    for dy in dys:
        for dx in dxs:
            rs._xdo("mousemove", tx + dx, ty + dy, "sleep", 0.3)
            c = g.i32(p, CURSOR)
            curs.append((dx, dy, c) if len(dxs) > 1 else (dy, c))
            if want is not None and c == want:
                best = (dx, dy)
                break
        if best:
            break
    if best is None:
        best = next(((0, cc[0]) for cc in curs if len(cc) == 2 and want is None and cc[1] not in (0, 1, -1)), (0, dys[0]))
    rs._xdo("mousemove", tx + best[0], ty + best[1], "sleep", 0.4, "mousedown", 1, "sleep", 0.3, "mouseup", 1, "sleep", 1.2)
    if len(dxs) > 1:
        curs = sorted({c for *_, c in curs}) + [("hit", best)]
    rs._press(400, 600, 3)
    rs.ui_clock(game, False)
    return [t for t in es._taps(p, n0) if t[0] not in (15, 16)], curs, selected


def _key36(t):
    return (t[0], *t[2:])  # GCT 36 minus the tribe (it differs by construction)


def uitap_dig_moat():
    game = _ui_game()
    p = game.pid
    _supply(game, buy=(("crossbows", 1),))
    keep = es._keep(p)
    view = rs._View(p)
    army = _army(game, {24: 4, 23: 3})
    spears, xbows = army[24], army[23]
    a, b = _free_line(p, [keep["x"] - 6, keep["y"] + 30], n=7)
    game.plan_moat(*a, *b)
    g.advance(5, pid=p)
    half = len(spears) // 2
    ui, curs, sel = _ui_order(game, view, spears[:half], (a[0] + 2, a[1]))
    tile = (ui[0][3], ui[0][4]) if ui and ui[0][0] == g.ATTACK else (a[0] + 2, a[1])  # the tile the UI's click resolved to
    st, _ = rs.sdk_tap(game, lambda: game.dig_moat(spears[half:], *tile))
    st = [tuple(t) for t in st if t[0] == g.ATTACK]
    ui_x, curs_x, sel_x = _ui_order(game, view, xbows, (a[0] + 4, a[1])) if xbows else ([], [], False)
    sdk_x = es._try(lambda: game.dig_moat(xbows, a[0] + 4, a[1]))[0] if xbows else "none"
    g.advance(3000, pid=p)
    dug = [hex(_logic(p, x, a[1]) & 0x40000000) for x in range(a[0], b[0] + 1)]
    view.center(a[0] + 3, a[1])
    rs._ui_shot("g5-moat-dug")
    ok = len(ui) == 1 and len(st) == 1 and _key36(ui[0]) == _key36(st[0]) and ui[0][2] == g.I_DIG_MOAT \
        and not any(t[0] == g.ATTACK and t[2] == g.I_DIG_MOAT for t in ui_x) and sdk_x == "refused" and sel and sel_x
    return [("dig_moat", ok, ui, st, f"selected {sel}, cursor {curs}; crossbowmen (selected {sel_x}, cursor {curs_x}) "
                                     f"UI {ui_x}, SDK {sdk_x}; dug bits after 1500 ticks {dug}")]


SNAKE = "skirmish-snake-real-v2"  # the Snake plans and digs a moat early (42 dug tiles by tick 6251, probe)


def _enemy_moat(game, most=12000):
    """Run until the computer lord has dug moat tiles the game lets us fill; (fillable tiles, our own dug tile check)."""
    p = game.pid
    waited = 0
    while waited < most:
        t = g.Terrain(p)
        moat = [i for i in range(g.N_TILES) if t.logic[i] & g.L_MOAT]
        fill = [i for i in moat if g.game_call(g.FILLABLE, g.TMS, i, pid=p) != 0]
        if len(fill) >= 4:
            return [rs._tile_xy(t, i) for i in fill], len(moat)
        g.advance(500, pid=p)
        waited += 500
    return [], 0


def uitap_fill_moat():
    """Spearmen selected over a tile of the Snake's dug moat (the UI's fill cursor), then the SDK's fill_moat at another."""
    game = rs.ui_game(SNAKE, sdk_level=5, tick_budget=10 ** 7)
    p = game.pid
    _supply(game, buy=())
    view = rs._View(p)
    spears = _army(game, {24: 6})[24]
    fill, n_moat = _enemy_moat(game)
    if not fill:
        return [("fill_moat", False, [], [], "no fillable moat tile appeared")]
    keep = es._keep(p)
    fill.sort(key=lambda xy: abs(xy[0] - keep["x"]) + abs(xy[1] - keep["y"]))
    half = len(spears) // 2  # selected where they stand, the moat clicked across the map (walking up first got them killed)
    ui, curs, sel = _ui_order(game, view, spears[:half], fill[0], dys=(0, -8, 8, -16), want=-1)
    tile = (ui[0][3], ui[0][4]) if ui and ui[0][0] == g.ATTACK else fill[0]
    other = next((xy for xy in fill if xy != tile), fill[-1])
    try:
        st, _ = rs.sdk_tap(game, lambda: game.fill_moat(spears[half:], *other))
        st = [tuple(t) for t in st if t[0] == g.ATTACK]
    except Exception as e:  # noqa: BLE001
        st = [repr(e)]
    # our own dug moat is not fillable: the UI showed no fill cursor over it (cursor -10), the game's list has no entry
    ok = len(ui) == 1 and len(st) == 1 and isinstance(st[0], tuple) and ui[0][2] == g.I_FILL_MOAT \
        and (st[0][0], *st[0][2:3], *st[0][5:]) == (ui[0][0], *ui[0][2:3], *ui[0][5:]) and (st[0][3], st[0][4]) == other
    return [("fill_moat", ok, ui, st, f"Snake's moat {n_moat} tiles, fillable {len(fill)}; UI clicked {tile}, SDK at {other}; "
                                      f"selected {sel}, cursor {curs}")]


def _wall_with_brazier(game, view, near):
    """An own stone wall line and a brazier put on it from the UI (its tuple) - or None."""
    p = game.pid
    w1, w2 = _free_line(p, near, n=6)
    game.build_wall(*w1, *w2, kind="wall")
    g.advance(5, pid=p)
    for dy in (-30, -40, -20, -50):
        got = [t for t in _ui_click(game, view, ICONS["brazier"], (w1[0] + 2, w1[1]), dy=dy) if t[0] == g.DECORATE]
        if got:
            g.advance(5, pid=p)
            return w1, w2, got
    return w1, w2, []


def uitap_brazier():
    """A brazier from the UI on top of one stone wall; the SDK's build('brazier') on a second wall at the same tile of it
    (checked before either is placed, then placed). Same tuple apart from the position."""
    game = _ui_game()
    p = game.pid
    _supply(game, buy=(("stone", 10),))
    keep = es._keep(p)
    view = rs._View(p)
    a, b = _free_line(p, [keep["x"] - 6, keep["y"] + 30], n=6)
    a2, b2 = _free_line(p, [a[0], a[1] + 5], n=6, avoid={(x, a[1] + e) for x in range(a[0] - 1, b[0] + 2) for e in (-1, 0, 1)})
    game.build_wall(*a, *b, kind="wall")
    game.build_wall(*a2, *b2, kind="wall")
    g.advance(5, pid=p)
    before = {x: es._try(lambda: game._decorate("brazier", x, a2[1], queue=False))[0] for x in range(a2[0], b2[0] + 1)}
    ui = []
    for dy in (-30, -40, -20, -50):
        ui = [t for t in _ui_click(game, view, ICONS["brazier"], (a[0] + 2, a[1]), dy=dy) if t[0] == g.DECORATE]
        if ui:
            break
    g.advance(5, pid=p)
    if not ui:
        return [("brazier", False, ui, [], f"the UI queued no brazier; SDK would accept on the second wall {before}")]
    x, y = ui[0][2] // 8, ui[0][3] // 8
    tx = a2[0] + x - a[0]
    st, _ = rs.sdk_tap(game, lambda: game.build("brazier", tx, a2[1]))
    st = [tuple(t) for t in st if t[0] == g.DECORATE]
    g.advance(5, pid=p)
    again = es._try(lambda: game._decorate("brazier", tx, a2[1], queue=False))[0]
    key = lambda t: (t[0], t[1], t[4], t[5])  # p5: the UI leaves whatever the last command had there (0x4458B4)
    ok = len(st) == 1 and key(ui[0]) == key(st[0]) and (st[0][2] // 8, st[0][3] // 8) == (tx, a2[1]) and again == "refused"
    return [("brazier", ok, ui, st, f"UI brazier at ({x},{y}) on wall {a}-{b}; SDK at ({tx},{a2[1]}) on wall {a2}-{b2}; "
                                    f"SDK check before {before}; refused there afterwards {again == 'refused'}")]


def uitap_light_pitch():
    game = _ui_game()
    p = game.pid
    _supply(game, buy=(("stone", 10), ("pitch", 10)))
    keep = es._keep(p)
    view = rs._View(p)
    archers = _army(game, {22: 6})[22]
    w1, w2, braz = _wall_with_brazier(game, view, [keep["x"] - 6, keep["y"] + 30])
    if not braz or len(archers) < 2:
        return [("light_pitch", False, braz, [], f"setup: brazier {braz}, archers {archers}")]
    bx, by = braz[0][2] // 8, braz[0][3] // 8
    game.move(archers, bx, by + 4)
    g.advance(400, pid=p)
    half = len(archers) // 2
    ui, curs, sel = _ui_order(game, view, archers[:half], (bx, by), dys=tuple(range(-10, -110, -8)), want=12,
                              dxs=(0, -10, 10, -20, 20))
    slot = ""
    if ui and ui[0][0] == g.ATTACK and ui[0][2] == g.I_LIGHT:
        with open(f"/proc/{p}/mem", "rb") as mem:
            mem.seek(g.FIRE_SPOTS + ui[0][3] * g.FIRE_SPOT_SIZE)
            slot = mem.read(g.FIRE_SPOT_SIZE).hex()
    try:
        st, _ = rs.sdk_tap(game, lambda: game.light_pitch(archers[half:], bx, by))
        st = [tuple(t) for t in st if t[0] == g.ATTACK]
    except Exception as e:  # noqa: BLE001 (the UI tuple still prints)
        st = [repr(e)]
    ok = len(ui) == 1 and len(st) == 1 and isinstance(st[0], tuple) and _key36(ui[0]) == _key36(st[0]) and ui[0][2] == g.I_LIGHT
    return [("light_pitch", ok, ui, st, f"selected {sel}, cursor {curs} (12 = light); brazier ({bx},{by}); the UI's slot bytes {slot}")]


def uitap_oil(pour):
    game = _ui_game()
    p = game.pid
    _supply(game)
    keep = es._keep(p)
    view = rs._View(p)
    eng = _army(game, {30: 6})[30]
    sm = _built(game, "oil_smelter", [keep["x"] + 12, keep["y"] + 20], ticks=600)
    game.move(eng, sm["x"] + 2, sm["y"] + 7)
    g.advance(300, pid=p)
    half = len(eng) // 2
    if not pour:
        ui, curs, sel = _ui_order(game, view, eng[:half], (sm["x"] + 2, sm["y"] + 2), dys=(-10, -20, 0, -30), want=2)
        st, _ = rs.sdk_tap(game, lambda: game.oil_duty(eng[half:], sm["id"]))
        st = [tuple(t) for t in st if t[0] == g.ATTACK]
        ok = len(ui) == 1 and len(st) == 1 and _key36(ui[0]) == _key36(st[0]) and ui[0][2] == g.I_OIL_DUTY
        return [("oil_duty", ok, ui, st, f"selected {sel}, cursor {curs}")]
    game.oil_duty(eng, sm["id"])
    fields = lambda i: tuple(struct.unpack_from("<h", es_blob(p, i), off)[0] for off in (0x2C0, 0x2A0, 0x2A2, 0x2C2))
    states = []
    for _ in range(8):
        g.advance(250, pid=p)
        states.append([(i, *fields(i)) for i in eng])
    print("oil states (id, +0x2C0, +0x2A0, +0x2A2, +0x2C2)", states, flush=True)
    # an engineer the game would let pour (selection mode 20: +0x2A0 == 0, 0x5364C0), not the one boiling at the smelter
    carriers = [i for i in eng if fields(i)[1] == 0 and fields(i)[0] != states[-1][0][1]] or eng[1:]
    u0 = next(u for u in g.units(p) if u["id"] == carriers[0])
    ui, curs, sel = _ui_order(game, view, carriers[:1], (u0["x"] + 4, u0["y"] + 4), dys=(0, -8, 8))
    st, _ = rs.sdk_tap(game, lambda: game.pour_oil(carriers[1:2], u0["x"] + 4, u0["y"] + 4))
    st = [tuple(t) for t in st if t[0] == g.ATTACK]
    ok = len(ui) == 1 and len(st) == 1 and _key36(ui[0]) == _key36(st[0]) and ui[0][2] == g.I_POUR_OIL
    return [("pour_oil", ok, ui, st, f"selected {sel}, cursor {curs}")]


def es_blob(p, i):
    with open(f"/proc/{p}/mem", "rb") as mem:
        mem.seek(g.UNITS + i * g.UNIT_SIZE)
        return mem.read(g.UNIT_SIZE)


def uitap_mount(name):
    game = _ui_game()
    p = game.pid
    _supply(game)
    keep = es._keep(p)
    view = rs._View(p)
    towers = [_built(game, "round_tower", [keep["x"] + 16 + 8 * k, keep["y"]], ticks=700) for k in range(2)]
    ui = []
    for dy in (-60, -80, -45, -100):
        ui = [t for t in _ui_click(game, view, ICONS[name], (towers[0]["x"] + 2, towers[0]["y"] + 2), dy=dy) if t[0] == g.MOUNT]
        if ui:
            break
    g.advance(50, pid=p)
    st, _ = rs.sdk_tap(game, lambda: game.build(name, towers[1]["x"] + 3, towers[1]["y"] + 3))
    st = [tuple(t) for t in st if t[0] == g.MOUNT]
    g.advance(50, pid=p)
    eng = [u for u in g.units(p) if u["type"] == g.MOUNTS[name][1]]
    t0, t1 = towers
    shift = lambda t: (t[0], t[1] + (t1["x"] - t0["x"]) * 8, t[2] + (t1["y"] - t0["y"]) * 8, *t[3:])
    ok = len(ui) == 1 and len(st) == 1 and shift(ui[0]) == st[0] and len(eng) == 2
    return [(name, ok, ui, st, f"towers {[(t['x'], t['y']) for t in towers]}; {name} units {[(u['id'], u['x'], u['y']) for u in eng]}")]


# ---- live checks (each arm in its own container, same save and seed)
def _parallel(fn, args):
    def one(i_arg):
        i, arg = i_arg
        name = f"{os.environ.get('CRUSADER_CONTAINER', 'g5')}-{i}"
        r = subprocess.run([sys.executable, __file__, "_one", fn.__name__, name, json.dumps(arg)], capture_output=True, text=True)
        subprocess.run(["docker", "rm", "-f", name], capture_output=True)
        lines = [ln for ln in r.stdout.splitlines() if ln.startswith("RESULT ")]
        if not lines:
            raise RuntimeError(f"{fn.__name__}{arg} failed: {r.stdout[-800:]} {r.stderr[-1500:]}")
        return json.loads(lines[-1][7:])
    with ThreadPoolExecutor(len(args)) as ex:
        return list(ex.map(one, enumerate(args)))


def _ring(game, gate_name, near, w=13, h=9):
    """A closed ring of own stone wall with a gatehouse in its south side, the walls meeting the gatehouse's middle row.
    Returns (gatehouse, inside point, outside point, ring box)."""
    p = game.pid
    gh = _built(game, gate_name, near, ticks=500)
    n = g.BUILDINGS[gate_name][1]
    gx, gy = gh["x"], gh["y"]
    row = gy + n // 2
    x0, x1, y0 = gx - (w - n) // 2, gx + n - 1 + (w - n) // 2, row - h
    for line in (((x0, row), (gx - 1, row)), ((gx + n, row), (x1, row)), ((x0, y0), (x1, y0)),
                 ((x0, y0 + 1), (x0, row - 1)), ((x1, y0 + 1), (x1, row - 1))):
        game.build_wall(*line[0], *line[1], kind="wall")
    g.advance(5, pid=p)
    return gh, (gx + n // 2, y0 + 3), (gx + n // 2, gy + n + 8), (x0, y0, x1, row)


def gate_run(close):
    game = _game(SKIRMISH)
    p = game.pid
    _supply(game, buy=(("stone", 30),), stockpiles=3)
    keep = es._keep(p)
    gh, inside, outside, box = _ring(game, "gatehouse", [keep["x"], keep["y"] + 24])
    t = g.Terrain(p)
    gaps = [(x, y) for x in range(box[0], box[2] + 1) for y in (box[1], box[3]) if not t.logic[t.tile(x, y)] & g.L_WALL
            and t.building[t.tile(x, y)] != gh["id"]] + \
           [(x, y) for x in (box[0], box[2]) for y in range(box[1], box[3]) if not t.logic[t.tile(x, y)] & g.L_WALL]
    spears = [u["id"] for u in g.units(p) if u["owner"] == 1 and u["type"] == 24]
    game.move(spears, *inside)
    g.advance(900, pid=p)
    pos0 = [(u["x"], u["y"]) for u in g.units(p) if u["id"] in spears]
    inside_n = sum(box[0] < x < box[2] and box[1] < y < box[3] for x, y in pos0)
    if close:
        game.set_gate(gh["id"], False)
    g.advance(300, pid=p)
    phase = _gate_state(p, gh["id"])
    game.move(spears, *outside)
    g.advance(1500, pid=p)
    pos = [(u["x"], u["y"]) for u in g.units(p) if u["id"] in spears]
    out_n = sum(y > box[3] + 2 for _, y in pos)
    return {"gate": [gh["x"], gh["y"]], "box": list(box), "gaps": gaps, "phase": phase, "inside_before": inside_n,
            "units": len(spears), "outside_after": out_n, "pos": pos}


def cmd_gate(a):
    closed, opened = _parallel(gate_run, [[True], [False]])
    ok = (not closed["gaps"] and closed["phase"] == 2 and closed["inside_before"] == closed["units"] > 0
          and closed["outside_after"] == 0 and opened["phase"] == 0 and opened["inside_before"] == opened["units"]
          and opened["outside_after"] == opened["units"])
    print(f"GATE {'PASS' if ok else 'FAIL'} gatehouse at {closed['gate']} in a closed wall ring {closed['box']} (gaps {closed['gaps']}): "
          f"closed (phase {g.GATE_PHASES.get(closed['phase'])}): {closed['inside_before']}/{closed['units']} spearmen inside, "
          f"{closed['outside_after']} reached the outside point | open (phase {g.GATE_PHASES.get(opened['phase'])}): "
          f"{opened['inside_before']}/{opened['units']} inside, {opened['outside_after']} reached it")
    sys.exit(0 if ok else 1)


def moat_run(moat):
    """A closed ring of own stone wall with a 3-tile gap in its south side; 4 spearmen inside, 4 diggers outside; (moat) a
    moat planned across the gap and dug by the diggers until the tiles are no longer land; then the spearmen inside are
    ordered to a point outside."""
    game = _game(SKIRMISH)
    p = game.pid
    _supply(game, buy=(("stone", 30),), stockpiles=3)
    keep = es._keep(p)
    army = _army(game, {24: 8})
    testers, diggers = army[24][:4], army[24][4:]
    s0 = game.find_sites("large_gatehouse", 1, [keep["x"], keep["y"] + 24])[0]  # a clear 7x7 to anchor the ring
    x0, y0, x1, row = s0["x"] - 3, s0["y"] - 6, s0["x"] + 9, s0["y"] + 3
    gap = [(s0["x"] + 2 + k, row) for k in range(3)]
    for line in (((x0, row), (gap[0][0] - 1, row)), ((gap[-1][0] + 1, row), (x1, row)), ((x0, y0), (x1, y0)),
                 ((x0, y0 + 1), (x0, row - 1)), ((x1, y0 + 1), (x1, row - 1))):
        game.build_wall(*line[0], *line[1], kind="wall")
    g.advance(5, pid=p)
    inside, outside = (gap[1][0], y0 + 3), (gap[1][0], row + 10)
    game.move(testers, *inside)
    game.move(diggers, gap[1][0], row + 4)
    g.advance(900, pid=p)
    ins = lambda: [u for u in g.units(p) if u["id"] in testers and x0 < u["x"] < x1 and y0 < u["y"] < row]
    n_in = len(ins())
    stock0 = {k: v for k, v in game._stock().items() if k in ("gold", "wood", "stone")}
    plan_bits, dug, dig_ticks = [], [], 0
    if moat:
        game.plan_moat(gap[0][0] - 1, row, gap[-1][0] + 1, row)
        g.advance(5, pid=p)
        plan_bits = [hex(_logic(p, x, y) & g.L_MOAT_PLAN) for x, y in gap]
        game.dig_moat(diggers, gap[1][0], row)
        while dig_ticks < 12000 and not all(_logic(p, x, y) & g.L_MOAT and not _logic(p, x, y) & g.L_MOAT_PLAN for x, y in gap):
            g.advance(200, pid=p)
            dig_ticks += 200
            if dig_ticks % 1000 == 0:
                dug.append((dig_ticks, [hex(_logic(p, x, y)) for x, y in gap]))
        dug.append((dig_ticks, [hex(_logic(p, x, y)) for x, y in gap]))
    stock1 = {k: v for k, v in game._stock().items() if k in ("gold", "wood", "stone")}
    n_in2 = len(ins())
    game.move(testers, *outside)
    g.advance(2000, pid=p)
    out_n = sum(u["y"] > row + 1 for u in g.units(p) if u["id"] in testers)
    return {"ring": [x0, y0, x1, row], "gap": gap, "units": len(testers), "diggers": len(diggers), "inside": n_in,
            "inside_before_order": n_in2, "plan_bits": plan_bits, "dug": dug, "dig_ticks": dig_ticks, "stock0": stock0,
            "stock1": stock1, "outside_after": out_n}


def cmd_moat(a):
    m, none = _parallel(moat_run, [[True], [False]])
    ok = (m["inside"] == m["units"] > 0 and all(b == hex(g.L_MOAT_PLAN) for b in m["plan_bits"]) and m["dig_ticks"] < 12000
          and m["stock0"] == m["stock1"] and m["inside_before_order"] == m["units"] and m["outside_after"] == 0
          and none["inside"] == none["units"] and none["outside_after"] == none["units"])
    print(f"MOAT {'PASS' if ok else 'FAIL'} wall ring {m['ring']} with a gap {m['gap']}: planned (plan bits {m['plan_bits']}, "
          f"gold/wood/stone {m['stock0']} -> {m['stock1']}: the plan costs nothing), dug by {m['diggers']} spearmen outside until "
          f"every gap tile is moat (plan bit 0x4000 gone, moat bit 0x40000000 set) ({m['dig_ticks']} ticks; tile logic {m['dug']}), {m['inside_before_order']} of {m['units']} inside when ordered out: "
          f"{m['outside_after']} crossed | no moat: {none['inside']}/{none['units']} inside, {none['outside_after']} crossed")
    sys.exit(0 if ok else 1)


def cmd_tunnel_why(a):
    """The Pig save: tunnel spots between our keep and his, the game's own check (the placement probe, which is what the
    UI asks) and the SDK's dig_tunnel, with no enemy wall on the map; then with one of our wall lines handed to the Pig
    (setup: its wall-owner byte, as G3b's ladder check). The flood 0x49B5B0 needs an enemy-team wall within 76 steps."""
    game = _game(PIG)
    p = game.pid
    g.advance(400, pid=p)
    for _ in range(3):
        g.queue_command(g.RECRUIT, 5, 0, pid=p)  # tunnelers (setup, raw as G3b)
    g.advance(300, pid=p)
    tun = [u["id"] for u in g.units(p) if u["owner"] == 1 and u["type"] == 5]
    t = g.Terrain(p)
    enemy = [i for i in range(g.N_TILES) if t.logic[i] & g.L_WALL and game._wall_owner(i) != 1]
    enemy_walls = len(enemy)
    counted = sum(1 for i in enemy if not t.logic[i] & 0x2)  # the flood skips wall tiles with logic 0x2 (a keep's own walls)
    keep = es._keep(p)
    spots = [(keep["x"] - 12 - 6 * k, keep["y"] + 14) for k in range(8)] + \
            [(keep["x"] + dx, keep["y"] + 14) for dx in (40, 55, 70, 75) if t.tile(keep["x"] + dx, keep["y"] + 14) is not None]

    def verdicts():
        out = []
        for x, y in spots:
            r = g.game_refuses("tunnel", x, y, p)
            found = g.i32(p, 0x12BB8FC)
            sdk = es._try(lambda: game.dig_tunnel(tun, x, y))
            if sdk[0] == "accepted":  # undo the queued dig: the next check must see the same map
                g.advance(2, pid=p)
                tt = g.Terrain(p)
                bid = tt.building[tt.tile(x + 1, y + 1)]
                if bid > 0:  # the entrance (BuildingType 85, not in the default name list): its uid from the record
                    _, _, _, uid = es._bt_at(p, x + 1, y + 1)
                    g.demolish(bid, uid, p)
                    g.advance(2, pid=p)
            out.append(((x, y), "refused" if r is not None else "accepted", sdk[0], found))
        return out
    before = verdicts()
    line = rs._enemy_line(game, p, length=7)
    g.advance(5, pid=p)
    after = verdicts()
    same = all(v[1] == v[2] for v in before + after)
    ok = bool(tun) and counted == 0 and all(v[1] == "refused" for v in before) and same \
        and any(v[1] == "accepted" for v in after) and any(v[1] == "refused" for v in after)
    print(f"TUNNEL-WHY {'PASS' if ok else 'FAIL'} Pig save, enemy wall tiles on the map {enemy_walls}, of them without logic 0x2 "
          f"(the only ones the tunnel flood 0x49B5B0 counts; 0x2 marks a keep's own walls) {counted}: spots (game, SDK) "
          f"{[(v[0], v[1], v[2]) for v in before]} | after one of our 7-tile wall lines {line[0]}-{line[-1]} is handed to the "
          f"Pig (setup write): {[(v[0], v[1], v[2]) for v in after]} | SDK == game at every spot: {same}; {len(tun)} tunnelers")
    sys.exit(0 if ok else 1)


def cmd_walls5(a):
    """Low wall and crenellations through build_wall at level 5: wall bits, height gained over the ground and the stone the
    game takes, next to a plain stone wall; delete_wall on an own wall tile (gone, stone back), an enemy wall tile (setup:
    a line of ours handed to player 2), a moat plan tile and a pitch tile."""
    game = _game(SKIRMISH)
    p = game.pid
    _supply(game, buy=(("stone", 30), ("pitch", 6)), stockpiles=3)
    keep = es._keep(p)
    rows = {}
    taken = set()
    for k, kind in enumerate(("wall", "low_wall", "wall_for_crenel")):
        a_, b_ = _free_line(p, [keep["x"] - 8, keep["y"] + 26 + 5 * k], n=6, avoid=taken)
        taken |= {(x, a_[1] + e) for x in range(a_[0] - 1, b_[0] + 2) for e in (-2, -1, 0, 1, 2)}
        t = g.Terrain(p)
        h0 = [t.height[t.tile(x, a_[1])] for x in range(a_[0], b_[0] + 1)]
        st0 = game._stock()["stone"]
        game.build_wall(*a_, *b_, kind="wall" if kind == "wall_for_crenel" else kind)
        g.advance(5, pid=p)
        rows[kind] = (a_, b_, h0, st0 - game._stock()["stone"])
    a_, b_, h0, _ = rows["wall_for_crenel"]
    st0 = game._stock()["stone"]
    game.build_wall(*a_, *b_, kind="crenel")
    g.advance(5, pid=p)
    rows["crenel"] = (a_, b_, h0, st0 - game._stock()["stone"])
    t = g.Terrain(p)
    report, ok = {}, True
    want = {"wall": (0x100, 90), "low_wall": (0x100, 60), "crenel": (0x300, 98)}
    for kind, (a_, b_, h0, cost) in rows.items():
        if kind == "wall_for_crenel":
            continue
        bits = [t.logic[t.tile(x, a_[1])] & 0x300 for x in range(a_[0], b_[0] + 1)]
        gain = [t.height[t.tile(x, a_[1])] - h for x, h in zip(range(a_[0], b_[0] + 1), h0)]
        report[kind] = {"bits": sorted({hex(v) for v in bits}), "height_gain": sorted(set(gain)), "stone": cost}
        ok &= all(v == want[kind][0] for v in bits) and set(gain) == {want[kind][1]} and cost > 0
    # delete_wall
    wa, wb = rows["wall"][0], rows["wall"][1]
    st0 = game._stock()["stone"]
    game.delete_wall(*wa)
    g.advance(5, pid=p)
    gone = not _logic(p, *wa) & g.L_WALL
    refund = game._stock()["stone"] - st0
    enemy = rs._enemy_line(game, p, length=3)
    g.advance(5, pid=p)
    r_enemy = es._try(lambda: game.delete_wall(*enemy[1]))[0]
    m1, _ = _free_line(p, [keep["x"] + 8, keep["y"] + 26], n=4, avoid=taken)
    game.plan_moat(m1[0], m1[1], m1[0] + 2, m1[1])
    pt, _ = _free_line(p, [keep["x"] + 8, keep["y"] + 32], n=4, avoid=taken)
    game.build("pitch_ditch", *pt)
    g.advance(30, pid=p)
    r_moat = es._try(lambda: game.delete_wall(*m1))[0]
    r_pitch = es._try(lambda: game.delete_wall(*pt))[0]
    ok &= gone and refund > 0 and r_enemy == "refused"
    rubric_clause = r_moat == "accepted" and r_pitch == "accepted"  # the rubric's moat/pitch clause (the UI's Delete does nothing there)
    print(f"WALLS5 {'PASS' if ok and rubric_clause else 'FAIL'} {report}; delete_wall on an own wall tile {wa}: gone {gone}, "
          f"stone back {refund}; on an enemy wall tile {enemy[1]}: {r_enemy}; on a moat plan tile {m1}: {r_moat}; on a pitch tile "
          f"{pt}: {r_pitch} (the 1.41 Delete tool sends nothing on those: uitap delete_wall)")
    sys.exit(0 if ok and rubric_clause else 1)


def _def5_session(sdk):
    sdk.advance(500)
    keep = next(b for b in sdk.state()["buildings"] if b["type"] == "keep")
    near = [keep["x"], keep["y"] + 18]
    gh = None
    for s_ in sdk.find_sites("gatehouse", 3, near):
        try:
            sdk.build("gatehouse", s_["x"], s_["y"])
            gh = s_
            break
        except Exception:
            continue
    sdk.advance(500)
    gate = next(b for b in sdk.state()["buildings"] if b["type"] == "gatehouse")
    sdk.set_gate(gate["id"], False)
    sdk.advance(300)
    sdk.set_gate(gate["id"], True)
    x0, y0 = gh["x"] - 8, gh["y"] + 8
    sdk.build_wall(x0, y0, x0 + 3, y0, kind="low_wall")
    sdk.build_wall(x0, y0 + 3, x0 + 3, y0 + 3, kind="wall")
    sdk.advance(20)
    sdk.build_wall(x0, y0 + 3, x0 + 2, y0 + 3, kind="crenel")
    sdk.delete_wall(x0 + 3, y0)
    sdk.plan_moat(x0, y0 + 6, x0 + 4, y0 + 6)
    sdk.advance(20)
    sdk.plan_moat(x0, y0 + 6, x0 + 1, y0 + 6, dig=False)
    for name in ("killing_pit", "dog_cage"):
        for s_ in sdk.find_sites(name, 3, [gh["x"] + 8, gh["y"] + 8]):
            try:
                sdk.build(name, s_["x"], s_["y"])
                break
            except Exception:
                continue
    sdk.advance(1600)


def cmd_def5(a):
    if not a.replay:
        rs.fail("def5: use --replay")
    from pathlib import Path
    task = "skirmish-ai-real-v6"
    sdk = rs.fresh_bridge(task, seed=1)
    _def5_session(sdk)
    rs.finish_run()
    out = rs.side_log()
    Path("/root/g5").mkdir(exist_ok=True)
    Path("/root/g5/def5-log.jsonl").write_text("".join(json.dumps(e, sort_keys=True) + "\n" for e in out))
    ok_cmds = [e for e in out if e["kind"] == "command" and e["ok"]]
    used = sorted({e["cmd"] for e in ok_cmds})
    builds = sorted({e["args"].get("building") for e in ok_cmds if e["cmd"] == "build"})
    kinds = sorted({e["args"].get("kind") for e in ok_cmds if e["cmd"] == "build_wall"})
    print(f"logged run: accepted commands {used}; builds {builds}; wall kinds {kinds}", flush=True)
    sdk = rs.fresh_bridge(task, seed=1)
    for e in ok_cmds:
        sdk._call(e["cmd"], **e["args"])
    rs.finish_run()
    log = rs.side_log()
    subprocess.run(["docker", "rm", "-f", rs.SIDE], capture_output=True)
    months = [{k: v for k, v in e.items() if k not in ("prev", "mac")} for e in log if e["kind"] == "event" and e["type"] == "month_end"]
    ends = [{k: v for k, v in e.items() if k not in ("prev", "mac", "seq")} for e in log if e["kind"] == "event" and e["type"] == "match_end"]
    Path("/root/g5/def5-replay.json").write_text(json.dumps(months) + "\n")
    Path("/root/g5/def5-replay.json.events").write_text(json.dumps(ends) + "\n")
    r = subprocess.run([sys.executable, str(rs.ROOT / "tools/film.py"), "compare", "/root/g5/def5-log.jsonl", "/root/g5/def5-replay.json"],
                       capture_output=True, text=True)
    print(r.stdout.strip() or r.stderr[-500:])
    new = {"set_gate", "plan_moat", "delete_wall"} & set(used)
    sys.exit(r.returncode or (0 if len(new) >= 3 else 1))


def mounted_run(manned):
    """Invasion scenario: a round tower each side of the keep's front, a mangonel on one and a ballista on the other (the
    UI's GCT 42 through build()), 4 engineers; (manned) man() each with 2, else left unmanned. From when the invaders come
    within 25 tiles, 2500 ticks: invader hp lost within 20 tiles of the towers, and invaders killed."""
    game = _inv_game()
    p = game.pid
    _supply(game, buy=(("stone", 30), ("wood", 10)), stockpiles=3)
    keep = es._keep(p)
    eng = _army(game, {30: 4})[30]
    towers = []
    for dx in (-12, 12):
        s0 = game.find_sites("round_tower", 1, [keep["x"] + dx, keep["y"] + 8])[0]
        game.build("round_tower", s0["x"], s0["y"])
        towers.append(s0)
        g.advance(5, pid=p)
    g.advance(900, pid=p)
    for name, t in zip(("mangonel", "ballista"), towers):
        game.build(name, t["x"] + 3, t["y"] + 3)
    g.advance(60, pid=p)
    engines = [u for u in g.units(p) if u["owner"] == 1 and u["type"] in (41, 61)]
    if manned:
        for e, crew in zip(sorted(engines, key=lambda u: u["type"]), (eng[:2], eng[2:4])):
            game.man(crew, e["id"])
    g.advance(2000, pid=p)
    crews = {str(e["type"]): struct.unpack_from("<h", es_blob(p, e["id"]), g.U_CREW)[0] for e in engines}
    where = [(u["x"], u["y"], struct.unpack_from("<h", es_blob(p, u["id"]), 0x2C0)[0]) for u in g.units(p) if u["id"] in eng]
    c = (sum(t["x"] for t in towers) // 2 + 3, sum(t["y"] for t in towers) // 2 + 3)
    waited = _until_near(p, c, r=25)
    prev = _foes(p)
    n0, lost = len(prev), 0
    for _ in range(500):
        g.advance(5, pid=p)
        now = _foes(p)
        for uid, u in prev.items():
            if max(abs(u["x"] - c[0]), abs(u["y"] - c[1])) <= 20:
                v = now.get(uid)
                lost += u["hp"] - (v["hp"] if v else 0)
        prev = now
    return {"engines": sorted((e["type"], e["x"], e["y"]) for e in engines), "crews": crews, "waited": waited, "where": where,
            "lost": lost, "killed": n0 - len(prev), "engineers": len(eng)}


def cmd_mounted(a):
    man, idle = _parallel(mounted_run, [[True], [False]])
    ok = sorted(t for t, *_ in man["engines"]) == [41, 61] and man["crews"] == {"41": 2, "61": 2} \
        and idle["crews"] == {"41": 0, "61": 0} and man["lost"] > idle["lost"]
    print(f"MOUNTED {'PASS' if ok else 'FAIL'} a mangonel (41) and a ballista (61) put on two round towers through build(): "
          f"engines {man['engines']}, crews after man() {man['crews']} (engineers x, y, state {man['where']}); invader hp lost within 20 tiles of the towers over 2500 "
          f"ticks {man['lost']} (killed {man['killed']}) | same towers, engines unmanned (crews {idle['crews']}): hp lost "
          f"{idle['lost']} (killed {idle['killed']})")
    sys.exit(0 if ok else 1)


def refuse_run():
    game = _game(SKIRMISH)
    p = game.pid
    g.advance(500, pid=p)
    keep = es._keep(p)
    t = g.Terrain(p)
    bs = g.buildings(p, t, game.bt_names)
    enemy_b = next(b for b in bs if b["owner"] not in (0, 1))
    lord = next(u["id"] for u in g.units(p) if u["owner"] == 1 and u["type"] == 55)
    enemy_u = next(u["id"] for u in g.units(p) if u["owner"] not in (0, 1) and u["type"] in game.unit_names)
    enemy_wall = next(rs._tile_xy(t, i) for i in range(g.N_TILES) if t.logic[i] & g.L_WALL and game._wall_owner(i) != 1)
    free, _ = _free_line(p, [keep["x"] - 6, keep["y"] + 20], n=4)
    rows = []

    def no(label, fn, must=None):
        got = es._try(fn)
        rows.append([label, got[0] == "refused" and (must is None or must in got[1]), got[1] if got[0] == "refused" else got])
    no("set_gate on an enemy building", lambda: game.set_gate(enemy_b["id"], False))
    no("set_gate on your keep (not a gate)", lambda: game.set_gate(keep["id"], False), "not a gatehouse")
    no("set_gate open='yes'", lambda: game.set_gate(keep["id"], "yes"))
    no("plan_moat diagonal", lambda: game.plan_moat(free[0], free[1], free[0] + 2, free[1] + 2))
    no("plan_moat off the map", lambda: game.plan_moat(-5, 3, -1, 3))
    no("dig_moat by the lord (not a digger)", lambda: game.dig_moat([lord], *free), "dig moats")
    no("dig_moat on a tile with no plan", lambda: game.dig_moat([lord], *free))
    no("dig_moat with an enemy unit", lambda: game.dig_moat([enemy_u], *free))
    no("fill_moat by the lord", lambda: game.fill_moat([lord], *free), "fill moats")
    no("delete_wall on an enemy wall tile", lambda: game.delete_wall(*enemy_wall), "not one of your wall tiles")
    no("delete_wall on open ground", lambda: game.delete_wall(*free))
    no("light_pitch by the lord", lambda: game.light_pitch([lord], *free), "archers")
    no("light_pitch where there is no brazier", lambda: game.light_pitch([lord], *free))
    no("oil_duty by the lord", lambda: game.oil_duty([lord], keep["id"]), "engineers")
    no("pour_oil by the lord", lambda: game.pour_oil([lord], *free), "engineers")
    no("build mangonel on open ground", lambda: game.build("mangonel", *free), "square or round towers")
    no("build ballista on the enemy's building", lambda: game.build("ballista", enemy_b["x"] + 1, enemy_b["y"] + 1))
    no("build drawbridge away from a gate", lambda: game.build("drawbridge", *free))
    no("build_wall crenel on open ground", lambda: game.build_wall(free[0], free[1], free[0] + 2, free[1], kind="crenel"), "plain walls")
    no("build oil_smelter without iron", lambda: game.build("oil_smelter", *game.find_sites("oil_smelter", 1, [keep["x"] + 8, keep["y"] + 12])[0].values()), "iron")
    no("build brazier on open ground", lambda: game.build("brazier", *free))
    return {"rows": rows}


def parity_refuse_run():
    import parity
    rs.cold_container()
    pg = parity.ParityGame(json.loads((rs.ROOT / "bridge/scenarios/skirmish-ai-real-v6.json").read_text()), seed=1)
    p = pg.pid
    pg.advance(500)
    keep = es._keep(p)
    site = pg.find_sites("gatehouse", 1, [keep["x"], keep["y"] + 18])[0]
    g.build("gatehouse", site["x"], site["y"], p, 81)  # setup (raw): a gatehouse, so only the camera rule can refuse
    pg.advance(400)
    gate = next(b for b in g.buildings(p, g.Terrain(p), pg.bt_names) if b["owner"] == 1 and b["type"] == "gatehouse")
    far = next(b for b in g.buildings(p, g.Terrain(p), pg.bt_names) if b["owner"] not in (0, 1))
    pg.look(far["x"], far["y"])  # the camera on the enemy
    rows = []
    for label, fn in (("set_gate", lambda: pg.set_gate(gate["id"], False)),
                      ("plan_moat", lambda: pg.plan_moat(site["x"], site["y"] + 8, site["x"] + 3, site["y"] + 8)),
                      ("delete_wall", lambda: pg.delete_wall(site["x"], site["y"] + 8)),
                      ("build brazier", lambda: pg.build("brazier", site["x"], site["y"])),
                      ("build mangonel", lambda: pg.build("mangonel", site["x"], site["y"])),
                      ("build drawbridge", lambda: pg.build("drawbridge", site["x"], site["y"] + 5))):
        got = es._try(fn)
        rows.append([f"parity: {label} off screen", got[0] == "refused" and "on screen" in got[1], got[1] if got[0] == "refused" else got])
    return {"rows": rows}


def cmd_def_refuse(a):
    r1, r2 = _parallel(refuse_run, [[]]), _parallel(parity_refuse_run, [[]])
    rows = r1[0]["rows"] + r2[0]["rows"]
    ok = all(r[1] for r in rows)
    print(f"DEF-REFUSE {'PASS' if ok else 'FAIL'}: " + " | ".join(f"{r[0]}: {'refused' if r[1] else 'BAD'} ({str(r[2])[:90]})" for r in rows))
    sys.exit(0 if ok else 1)


# ---- invasion harness: Castle Builder save, the scenario's own invasion brings infantry to the keep (G3b's FB check)
INV_SCEN, INV_SIEGE = "defense-siege-real", {"month": 2, "point": 4, "units": {"spearman": 15, "maceman": 10}}


def _inv_game(seed=1):
    return _game(INV_SCEN, seed=seed, siege=INV_SIEGE, tick_budget=40000)


def _foes(p):
    return {u["uid"]: u for u in g.units(p) if u["owner"] not in (0, 1) and u["type"] in (24, 26)}


def _band(p, centre, r0, r1, step=1):
    """Free tiles at Chebyshev distance r0..r1 from centre (every `step`-th), nearest ring first."""
    t = g.Terrain(p)
    out = []
    for r in range(r0, r1 + 1):
        for dx in range(-r, r + 1):
            for dy in range(-r, r + 1):
                if max(abs(dx), abs(dy)) == r and (dx + dy) % step == 0:
                    i = t.tile(centre[0] + dx, centre[1] + dy)
                    if i is not None and t.free(i):
                        out.append((centre[0] + dx, centre[1] + dy))
    return out


def _watch(p, tiles, ticks, every=5):
    """Every `every` ticks: invaders standing on one of `tiles`; for each such step, their hp change over it (and deaths
    on those tiles). Returns (steps on tiles, hp lost on them, died on them, all invaders killed)."""
    tiles = set(tiles)
    prev = _foes(p)
    n0 = len(prev)
    steps = lost = died = 0
    for _ in range(ticks // every):
        g.advance(every, pid=p)
        now = _foes(p)
        for uid, u in prev.items():
            if (u["x"], u["y"]) in tiles:
                steps += 1
                v = now.get(uid)
                if v is None:
                    died += 1
                else:
                    lost += max(0, u["hp"] - v["hp"])
        prev = now
    return steps, lost, died, n0 - len(prev)


def _until_near(p, centre, r=30, most=30000):
    waited = 0
    while waited < most and not any(max(abs(u["x"] - centre[0]), abs(u["y"] - centre[1])) <= r for u in _foes(p).values()):
        g.advance(100, pid=p)
        waited += 100
    return waited


def _front(game, n, r0=9, r1=10):
    """Wait for the invasion to spawn; the n free ring tiles r0..r1 from the keep nearest the invaders (both arms)."""
    p = game.pid
    keep = es._keep(p)
    c = (keep["x"] + 3, keep["y"] + 3)
    waited = 0
    while not _foes(p) and waited < 30000:
        g.advance(100, pid=p)
        waited += 100
    f = list(_foes(p).values())
    fx, fy = sum(u["x"] for u in f) / max(1, len(f)), sum(u["y"] for u in f) / max(1, len(f))
    band = sorted(_band(p, c, r0, r1), key=lambda xy: (xy[0] - fx) ** 2 + (xy[1] - fy) ** 2)[:n]
    return c, band, waited, len(f)


def kpit_run(pits):
    game = _inv_game()
    p = game.pid
    _supply(game, buy=(("wood", 30),), stockpiles=3)
    c, band, spawned, n_foes = _front(game, 25)
    placed = [xy for xy in band if pits and es._try(lambda: game.build("killing_pit", *xy))[0] == "accepted"]
    g.advance(20, pid=p)
    t = g.Terrain(p)
    built = [xy for xy in band if t.building[t.tile(*xy)] > 0]
    waited = _until_near(p, c, r=14)
    steps, lost, died, killed = _watch(p, band, 3000)
    return {"band": len(band), "placed": len(placed), "built": len(built), "spawned": spawned, "foes": n_foes, "waited": waited,
            "steps": steps, "lost": lost, "died": died, "killed": killed}


def cmd_kpit(a):
    pit, none = _parallel(kpit_run, [[True], [False]])
    ok = pit["built"] > 0 and pit["steps"] > 0 and (pit["died"] > 0 or pit["lost"] > 0) and none["steps"] > 0 \
        and none["died"] == 0 and none["lost"] == 0
    print(f"KPIT {'PASS' if ok else 'FAIL'} {pit['built']} killing pits on the {pit['band']} free tiles 9-10 out from the keep "
          f"nearest the scripted invasion ({pit['foes']} infantry): invader steps on a pit tile {pit['steps']}, hp lost there {pit['lost']}, died there "
          f"{pit['died']} (all killed {pit['killed']}) | no pits, same tiles: steps {none['steps']}, hp lost {none['lost']}, "
          f"died {none['died']} (all killed {none['killed']})")
    sys.exit(0 if ok else 1)


def uitap_man_mounted():
    """Engineers selected, then a click on a round tower carrying a mangonel (put up through build()): what the UI
    queues, and then the SDK's man() on a second such tower; crews after 1500 ticks."""
    game = _ui_game()
    p = game.pid
    _supply(game)
    keep = es._keep(p)
    view = rs._View(p)
    eng = _army(game, {30: 4})[30]
    towers = [_built(game, "round_tower", [keep["x"] + 16 + 8 * k, keep["y"]], ticks=700) for k in range(2)]
    for t in towers:
        game.build("mangonel", t["x"] + 3, t["y"] + 3)
    g.advance(60, pid=p)
    engines = sorted((u for u in g.units(p) if u["owner"] == 1 and u["type"] == 41), key=lambda u: u["x"])
    ui, curs, sel = _ui_order(game, view, eng[:2], (towers[0]["x"] + 2, towers[0]["y"] + 2),
                              dys=tuple(range(0, -120, -10)), dxs=(0, -12, 12))
    try:
        st, _ = rs.sdk_tap(game, lambda: game.man(eng[2:4], engines[1]["id"]))
        st = [tuple(t) for t in st if t[0] == g.ATTACK]
    except Exception as e:  # noqa: BLE001
        st = [repr(e)]
    g.advance(1500, pid=p)
    crews = [struct.unpack_from("<h", es_blob(p, e["id"]), g.U_CREW)[0] for e in engines]
    ok = len(ui) == 1 and len(st) == 1 and isinstance(st[0], tuple) and _key36(ui[0])[:2] == _key36(st[0])[:2] and crews == [2, 2]
    return [("man_mounted", ok, ui, st, f"towers {[(t['id'], t['x'], t['y']) for t in towers]}, engines {[(e['id'], e['x'], e['y']) for e in engines]}; "
                                        f"selected {sel}, cursor {curs}; crews after 1500 ticks {crews}")]


DEF_UITAPS = ("build_gatehouses", "build_drawbridge", "build_killing_pit", "build_dog_cage", "build_water_pot",
              "build_oil_smelter", "low_wall", "crenel", "pitch_ditch")


def cmd_uitap(a):
    act = a.action
    if act == "build_gatehouses":
        _, rows = uitap_buildings(["gatehouse", "gatehouse_turned", "large_gatehouse", "large_gatehouse_turned"])
    elif act in ("build_killing_pit", "build_dog_cage", "build_water_pot", "build_oil_smelter"):
        _, rows = uitap_buildings([act[6:]])
    elif act == "build_drawbridge":
        rows = uitap_drawbridge()
    elif act in ("low_wall", "crenel"):
        rows = uitap_walls([act])
    elif act == "pitch_ditch":
        rows = uitap_pitch()
    elif act == "set_gate":
        rows = uitap_set_gate()
    elif act == "release_dogs":
        rows = uitap_release_dogs()
    elif act == "delete_wall":
        rows = uitap_delete_wall()
    elif act in ("plan_moat", "unplan_moat"):
        rows = uitap_moat(act == "unplan_moat")
    elif act == "dig_moat":
        rows = uitap_dig_moat()
    elif act == "fill_moat":
        rows = uitap_fill_moat()
    elif act == "build_brazier":
        rows = uitap_brazier()
    elif act == "light_pitch":
        rows = uitap_light_pitch()
    elif act in ("oil_duty", "pour_oil"):
        rows = uitap_oil(act == "pour_oil")
    elif act in ("mount_mangonel", "mount_ballista"):
        rows = uitap_mount(act[6:])
    elif act == "man_mounted":
        rows = uitap_man_mounted()
    else:
        rs.fail(f"{act}: not built yet")
    n_ok = sum(ok for _, ok, *_ in rows)
    ok = n_ok == len(rows)
    print(f"UITAP {'PASS' if ok else 'FAIL'} {act}: " + " | ".join(f"{n} {'ok' if o else 'BAD'} UI {u} SDK {s} ({note})"
                                                               for n, o, u, s, note in rows))
    sys.exit(0 if ok else 1)


if __name__ == "__main__" and len(sys.argv) > 1 and sys.argv[1] == "_one":
    fn_name, args = sys.argv[2], json.loads(sys.argv[4])
    res = globals()[fn_name](*args)
    print("RESULT " + json.dumps(res), flush=True)
