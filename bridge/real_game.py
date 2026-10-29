"""Real Stronghold Crusader 1.41 backend: reads and drives a running game through /proc/<pid>/mem.

Exe: Crusader 1.41 HD, sha256 3bb0a8c1...ac5a, the same build OpenSHC targets (SHC_3BB0A8C1), so its
struct layouts and addresses apply directly. Time control and commands need the bench-bridge UCP3
module (bridge/ucp3): it pauses the game once the tick counter reaches a target we write, and runs a
per-frame mailbox that hands our commands to the game's own GameSynchronyState::queueCommand.
Addresses below were checked live against the screen on 2026-10-28; see .ultragoal/memory/facts.md.

  python3 real_game.py               # current state as JSON (run as root next to the game)
  python3 real_game.py start         # drive the menus into a fresh, paused Castle Builder match
  python3 real_game.py advance N     # run exactly N ticks
"""
import array
import heapq
import json
import os
import re
import struct
import subprocess
import sys
import time

# Player 1 record (OpenSHC PlayerData, base 0x0115F7EC, stride 0x39F4)
PLAYER = 0x0115F7EC
POPULARITY_X100 = PLAYER + 0x60  # the book shows it rounded down
HOUSING = PLAYER + 0x74
POPULATION = PLAYER + 0x78
TAXES = PLAYER + 0x2188  # 0..11; 3 = no tax, 0..2 bribes
LAST_MONTHS_TAX = PLAYER + 0x2154  # lastMonthsIncomeTax: tax gold paid at the last game-month edge
LAST_MONTHS_BRIBE = PLAYER + 0x2140  # lastMonthsBribeTax: bribe charged at the last game-month edge
RATIONS = PLAYER + 0x218C  # 0 none .. 4 double; 2 = normal
STOCK = 0x0115FCBC  # int32 per good, same indices as UCP3's startResources table
GOODS = {"wood": 2, "hops": 3, "stone": 4, "iron": 6, "pitch": 7, "wheat": 9, "bread": 10, "cheese": 11,
         "meat": 12, "apples": 13, "ale": 14, "gold": 15, "flour": 16, "bows": 17, "crossbows": 18,
         "spears": 19, "pikes": 20, "maces": 21, "swords": 22, "leather_armor": 23, "metal_armor": 24}
FOODS = ("apples", "cheese", "meat", "bread")

# GameCore 0x01FE7D10
TICK = 0x01FE7DA8  # mapTimeInTicks
PAUSED = 0x01FEA054  # gamePausedLogical
SPEED = 0x01FE7DD8  # gameSpeedLevel: ~ticks per second; the UI caps it at 90, the loop accepts more
MENU = 0x01FE7D1C  # currentMenuViewType
MENU_ENTER_NAME, MENU_MAIN, MENU_MAP_CHOICE = 40, 41, 35
# Date (GameState.mapAndTime); a month is exactly 800 ticks (4 weeks of 200)
MONTH, YEAR = 0x0117CAB4, 0x0117CAB8
TICKS_PER_MONTH = 800

# Tile map (TileMapState 0x01A93208): tile = rowStart[y] + x, row y valid for tiles [end(y-1), end(y))
TMS = 0x01A93208
ROWS = 0x02337300  # 12-byte entries: (rowStart, xOffset, endTile)
N_TILES, MAP_SIDE = 80400, 400
LOGIC, LOGIC2, BUILDING_LAYER, HEIGHT, ORGANISM, UNIT_LAYER = 0x165160, 0x1B3FE0, 0x2029B0, 0x29FA30, 0x1DB590, 0x23D7E0
L_LAND, L_BUILDING, L_TREES, L_FARMLAND = 0x8000, 0x400, 0x3000, 0x4
# tile logic bits isBuildingPlacementAllowedAtTile (0x004F9A60) rejects outright
L_BLOCKED = 0x1 | 0x30 | 0x100000 | 0x200000 | 0x10000400 | 0xF000000 | L_FARMLAND | L_TREES
FARMABLE = 0x80 | 0x10  # Logic2 bits farms need: game accepted farms on 128 and 16, refused 0 and 2 (2026-10-28)
FARMS = {"wheat_farm", "hops_farm", "apple_orchard", "dairy_farm"}

# Buildings (OpenSHC BuildingsState 0x00F98520): record i at BUILDINGS_BASE + i*0x32C
BUILDINGS_BASE, BUILDING_SIZE = 0x00F98534, 0x32C
B_TYPE, B_OWNER, B_UID = 0xD2, 0xD6, 0xD8
BT_NAMES = {1: "hovel", 3: "woodcutter", 7: "hunters_post", 10: "stockpile", 17: "bakery", 18: "brewery",
            19: "granary", 20: "quarry", 22: "inn", 26: "market", 27: "well", 30: "wheat_farm", 31: "hops_farm",
            32: "apple_orchard", 33: "dairy_farm", 34: "mill", 36: "chapel", 37: "church"}

# Commands (OpenSHC Commands/GameCommandType.hpp)
PLACE_BUILDING, DESTROY_BUILDING, CHANGE_TAXES, CHANGE_RATIONS, BUY_OR_SELL, SAVE = 28, 29, 34, 35, 38, 39
DEMOLISH_REFUND = 50  # percent of the cost refunded, as the game's map demolish tool sends (asm 0x438AD3)
# In single player the save writer (0x495800 -> 0x4950B0) takes the file name from slot 2 of the save
# dialog's text box at 0x01652740 (it selects slot 2 at 0x495102, then reads box + 0x150 + 0xFA * slot).
SAVE_NAME = 0x01652740 + 0x150 + 0xFA * 2
SAVES_DIR = "/root/Stronghold Crusader/Saves"  # Wine's Documents is /root in the container
# Command building type (OpenSHC MappersEnum) and footprint side from the exe's size table (0x004FA550).
# (x, y) is the footprint's top-left tile.
BUILDINGS = {
    "woodcutter": (51, 3), "stockpile": (52, 5), "hovel": (54, 4), "quarry": (56, 6), "keep": (60, 7),
    "wheat_farm": (70, 9), "hops_farm": (71, 9), "apple_orchard": (72, 11), "dairy_farm": (73, 10),
    "mill": (74, 3), "bakery": (75, 4), "brewery": (76, 4), "market": (77, 5), "hunters_post": (78, 3),
    "granary": (80, 4), "inn": (92, 5), "chapel": (95, 6), "church": (96, 9), "well": (330, 3),
}
MAP_CHARS = {"hovel": "h", "woodcutter": "w", "market": "m", "chapel": "c", "apple_orchard": "a", "dairy_farm": "d",
             "hunters_post": "p", "wheat_farm": "f", "mill": "n", "bakery": "k", "granary": "g", "stockpile": "s",
             "quarry": "q", "brewery": "b", "inn": "i", "well": "o", "hops_farm": "j", "church": "c", "keep": "K"}

CONTAINER = os.environ.get("CRUSADER_CONTAINER", "sc")
IN_CONTAINER = os.path.exists("/opt/crusader")


try:
    from sim import GameError  # the bridge reports these as rejected commands
except ImportError:  # running standalone
    GameError = Exception


class RealGameError(GameError):
    pass


def game_pid():
    pids = subprocess.run(["pgrep", "-f", "Stronghold Crusader.exe"], capture_output=True, text=True).stdout.split()
    if not pids:
        raise RealGameError("game is not running")
    # the game is the largest process with that name; the others are Wine launcher stubs
    return max(pids, key=lambda p: int(open(f"/proc/{p}/statm").read().split()[1]))


def i32(pid, addr):
    with open(f"/proc/{pid}/mem", "rb") as mem:
        mem.seek(addr)
        return int.from_bytes(mem.read(4), "little", signed=True)


def write_i32(pid, addr, value):
    with open(f"/proc/{pid}/mem", "r+b") as mem:
        mem.seek(addr)
        mem.write(int(value).to_bytes(4, "little", signed=True))


def _ucp_log(pid):
    return open(f"/proc/{pid}/root/opt/crusader/ucp3.log", errors="replace").read()


def target_address(pid):
    return int(re.findall(r"advance target at 0x([0-9A-F]+)", _ucp_log(pid))[-1], 16)


def mailbox_address(pid):
    return int(re.findall(r"command mailbox at 0x([0-9A-F]+)", _ucp_log(pid))[-1], 16)


def wait_for(pred, timeout, what, every=0.05):
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            if pred():
                return
        except (RealGameError, OSError, IndexError, ValueError):
            pass  # game still starting
        time.sleep(every)
    raise RealGameError(f"timed out waiting for {what}")


# ---- menus

def _xdo(*args):
    cmd = ["xdotool", *map(str, args)]
    subprocess.run(cmd if IN_CONTAINER else ["docker", "exec", CONTAINER, *cmd], check=True)


def click(x, y):
    """The game ignores instant clicks, so press and release separately."""
    _xdo("mousemove", x, y)
    _xdo("mousedown", 1)
    time.sleep(0.15)
    _xdo("mouseup", 1)


def start_match(speed=1000, timeout=180):
    """From a freshly started game, reach a running Castle Builder match on the first map
    ("A Mighty Oasis"), paused by the hook. Every step waits on the game's own menu state."""
    wait_for(lambda: mailbox_address(game_pid()) and i32(game_pid(), MENU) == MENU_ENTER_NAME, timeout, "title screen")
    pid = game_pid()
    for screen, (x, y), nxt in ((MENU_ENTER_NAME, (509, 357), MENU_MAIN),      # Start Game
                                (MENU_MAIN, (430, 367), MENU_MAP_CHOICE),      # Castle Builder
                                (MENU_MAP_CHOICE, (825, 660), None)):          # next arrow: start the map
        for _ in range(10):
            if i32(pid, MENU) != screen:
                break
            click(x, y)
            try:
                wait_for(lambda: i32(pid, MENU) != screen, 5, f"menu {screen} to change")
            except RealGameError:
                continue
        if nxt is not None and i32(pid, MENU) != nxt:
            raise RealGameError(f"expected menu {nxt} after {screen}, got {i32(pid, MENU)}")
    wait_for(lambda: i32(pid, MENU) == MENU_IN_GAME and i32(pid, PAUSED) == 1, timeout, "match to start, paused")
    write_i32(pid, SPEED, speed)
    return pid


# Load dialog (main menu key icon -> Game Options -> Load). The modal id says which dialog is up; the list
# shows ResourceManager file names in the order of LOAD_ORDER (row -> file index), and a click on a row
# sets LOAD_SEL_INDEX (+ the scroll offset LOAD_SEL_OFFSET).
MODAL = 0x01126604
MODAL_NONE, MODAL_OPTIONS, MODAL_LOAD = 0, 44, 9
RESOURCES = 0x011BF130  # ResourceManager: +0 file count, +0xBC8 names char[500][1001]
LOAD_ORDER, LOAD_SEL_INDEX, LOAD_SEL_OFFSET = 0x01126E28, 0x01126624, 0x01126628
LOAD_ROWS, LOAD_ROW0_Y, LOAD_ROW_H = 15, 244, 20  # visible rows and their screen layout at 1024x768
MENU_IN_GAME = 14
LAST_LOAD_LIST = []  # the load dialog's rows at the last load_save, for checks


def save_names(pid):
    """File names in the load dialog, top row first."""
    with open(f"/proc/{pid}/mem", "rb") as mem:
        def name(i):
            mem.seek(RESOURCES + 0xBC8 + 1001 * i)
            return mem.read(1001).split(b"\0")[0].decode("latin-1")
        return [name(i32(pid, LOAD_ORDER + 4 * row)) for row in range(i32(pid, RESOURCES))]


def _click_until(pid, xy, done, what, tries=10):
    for _ in range(tries):
        if done():
            return
        click(*xy)
        try:
            wait_for(done, 3, what)
        except RealGameError:
            continue
    if not done():
        raise RealGameError(f"gave up waiting for {what}")


def seed_slot_address(pid):
    return int(re.findall(r"rng seed slot at 0x([0-9A-F]+)", _ucp_log(pid))[-1], 16)


def load_save(name, speed=1000, timeout=180, seed=None):
    """From a freshly started game, load the save called `name` through the game's own menus, checking
    every step against game state, and stop paused before the first tick after loading (at the saved
    tick). With a seed (> 0), bench-bridge re-seeds the game's RNG at the start of that first tick, so
    identical commands give identical games."""
    wait_for(lambda: mailbox_address(game_pid()) and i32(game_pid(), MENU) == MENU_ENTER_NAME, timeout, "title screen")
    pid = game_pid()
    _click_until(pid, (509, 357), lambda: i32(pid, MENU) == MENU_MAIN, "main menu")
    _click_until(pid, (640, 632), lambda: i32(pid, MODAL) == MODAL_OPTIONS, "Game Options dialog")
    _click_until(pid, (509, 305), lambda: i32(pid, MODAL) == MODAL_LOAD and i32(pid, RESOURCES) > 0, "Load dialog")
    global LAST_LOAD_LIST
    names = LAST_LOAD_LIST = save_names(pid)
    if names.count(name) != 1:
        raise RealGameError(f"save {name!r} is not in the load list exactly once: {names}")
    row = names.index(name)
    while row - i32(pid, LOAD_SEL_OFFSET) >= LOAD_ROWS:  # scroll down one row at a time
        off = i32(pid, LOAD_SEL_OFFSET)
        _click_until(pid, (812, 545), lambda: i32(pid, LOAD_SEL_OFFSET) > off, "load list to scroll")
    y = LOAD_ROW0_Y + LOAD_ROW_H * (row - i32(pid, LOAD_SEL_OFFSET))
    _click_until(pid, (560, y), lambda: i32(pid, LOAD_SEL_INDEX) + i32(pid, LOAD_SEL_OFFSET) == row, f"row {row} selected")
    if save_names(pid)[i32(pid, LOAD_SEL_INDEX) + i32(pid, LOAD_SEL_OFFSET)] != name:
        raise RealGameError(f"selected row is not {name!r}")
    if seed:
        write_i32(pid, seed_slot_address(pid), seed)
    if os.environ.get("BENCH_DRAW_EVERY"):  # draw every Nth running frame (bench-bridge; 1 = every frame)
        write_i32(pid, int(re.findall(r"draw every at 0x([0-9A-F]+)", _ucp_log(pid))[-1], 16),
                  max(1, int(os.environ["BENCH_DRAW_EVERY"])))
    _click_until(pid, (306, 503), lambda: i32(pid, MODAL) != MODAL_LOAD, "Load to start")
    wait_for(lambda: i32(pid, MENU) == MENU_IN_GAME and i32(pid, TICK) > 0 and i32(pid, PAUSED) == 1, timeout,
             "loaded match to pause before its first tick")
    write_i32(pid, SPEED, speed)
    return pid


# ---- terrain

class Terrain:
    """One snapshot of the tile layers."""

    def __init__(self, pid):
        with open(f"/proc/{pid}/mem", "rb") as mem:
            mem.seek(ROWS)
            rows = [struct.unpack("<iii", mem.read(12)) for _ in range(MAP_SIDE)]

            def layer(off, code, size):
                mem.seek(TMS + off)
                return array.array(code, mem.read(N_TILES * size))
            self.logic = layer(LOGIC, "i", 4)
            self.logic2 = layer(LOGIC2, "B", 1)
            self.building = layer(BUILDING_LAYER, "h", 2)
            self.height = layer(HEIGHT, "B", 1)
            self.unit = layer(UNIT_LAYER, "h", 2)
        self.row_start = [r[0] for r in rows]
        self.row_lo = [rows[y - 1][2] if y else 0 for y in range(MAP_SIDE)]
        self.row_hi = [r[2] for r in rows]

    def tile(self, x, y):
        if 0 <= y < MAP_SIDE and 0 <= x < MAP_SIDE:
            i = self.row_start[y] + x
            if self.row_lo[y] <= i < self.row_hi[y]:
                return i
        return None

    def free(self, i):
        lg = self.logic[i]
        return bool(lg & L_LAND) and not lg & L_BLOCKED and self.building[i] == 0 and self.unit[i] == 0

    def char(self, x, y, names):
        i = self.tile(x, y)
        if i is None:
            return " "
        lg = self.logic[i]
        if self.building[i]:
            return MAP_CHARS.get(names.get(self.building[i]), "B")
        if not lg & L_LAND:
            return "~"
        if lg & L_FARMLAND:
            return "f"
        if lg & L_BLOCKED:
            return "^"
        return "," if self.logic2[i] & FARMABLE else "."

    def site_error(self, building, x, y):
        kind, size = BUILDINGS[building]
        h = None
        for dy in range(size):
            for dx in range(size):
                i = self.tile(x + dx, y + dy)
                if i is None:
                    return "off the map"
                if not self.free(i):
                    return f"tile ({x + dx},{y + dy}) is not free"
                if building in FARMS and not self.logic2[i] & FARMABLE:
                    return f"tile ({x + dx},{y + dy}) is not farmable grass"
                h = self.height[i] if h is None else h
                if self.height[i] != h:
                    return f"ground is not flat at ({x + dx},{y + dy})"
        return None

    def find_sites(self, building, limit=5, near=(235, 230)):
        size = BUILDINGS[building][1]
        need_grass = building in FARMS
        logic, logic2, bld, unit = self.logic, self.logic2, self.building, self.unit
        # Each row as one big int, one byte per tile (1 = usable), so "size tiles in a row are usable" is size
        # shifted ANDs and "size rows" is size ANDs: whole rows at a time instead of tile by tile.
        rows = []
        for y in range(MAP_SIDE):
            start = self.row_start[y]
            lo, hi = max(self.row_lo[y], start), min(self.row_hi[y], start + MAP_SIDE)
            ok = bytearray(MAP_SIDE)
            ok[lo - start:hi - start] = bytes(
                1 if lg & L_LAND and not lg & L_BLOCKED and b == 0 and u == 0 and (g & FARMABLE or not need_grass) else 0
                for lg, b, u, g in zip(logic[lo:hi], bld[lo:hi], unit[lo:hi], logic2[lo:hi]))
            r = h = int.from_bytes(ok, "little")
            for k in range(1, size):
                h &= r >> (8 * k)
            rows.append(h)
        cx, cy = near
        spots = []
        for y in range(MAP_SIDE - size + 1):
            v = rows[y]
            for k in range(1, size):
                v &= rows[y + k]
            if v:
                dy2 = (y - cy) ** 2
                spots += [((m.start() - cx) ** 2 + dy2, m.start(), y)
                          for m in re.finditer(b"\x01", v.to_bytes(MAP_SIDE, "little"))]
        heapq.heapify(spots)  # same order as sorting them, popped only as far as needed
        out = []
        while spots and len(out) < limit:  # flatness is rare to fail; check it only on candidates
            _, x, y = heapq.heappop(spots)
            if self.site_error(building, x, y) is None:
                out.append({"x": x, "y": y})
        return out


def buildings(pid, terrain):
    """Player-1 buildings: id, type name, top-left tile."""
    first = {}
    for y in range(MAP_SIDE):
        for i in range(terrain.row_lo[y], terrain.row_hi[y]):
            b = terrain.building[i]
            if b > 0:
                x = i - terrain.row_start[y]
                fx, fy = first.get(b, (x, y))
                first[b] = (min(fx, x), min(fy, y))
    out = []
    with open(f"/proc/{pid}/mem", "rb") as mem:
        for b, (x, y) in sorted(first.items()):
            mem.seek(BUILDINGS_BASE + b * BUILDING_SIZE + B_TYPE)
            kind, _, owner, uid = struct.unpack("<hhhi", mem.read(10))
            name = "keep" if 40 <= kind <= 44 else BT_NAMES.get(kind)
            if name:  # skip keep doors, signposts, the campfire and other map furniture
                out.append({"id": b, "type": name, "x": x, "y": y, "owner": owner, "uid": uid})
    return out


def ascii_map(pid, terrain=None):
    terrain = terrain or Terrain(pid)
    names = {b["id"]: b["type"] for b in buildings(pid, terrain)}
    return "\n".join("".join(terrain.char(x, y, names) for x in range(MAP_SIDE)) for y in range(MAP_SIDE))


# ---- commands and time

def _counter_row(pid, what, player, n):
    addr = int(re.findall(rf"{what} at 0x([0-9A-F]+)", _ucp_log(pid))[-1], 16)
    with open(f"/proc/{pid}/mem", "rb") as mem:
        mem.seek(addr + 4 * n * player)
        return struct.unpack(f"<{n}i", mem.read(4 * n))


def delivered(pid, player=1):
    """Food workers delivered to the player's granaries since the game started (bench-bridge deposit hook;
    purchases, refunds and gifts are not counted)."""
    row = _counter_row(pid, "delivery counters", player, 32)
    return {f: row[GOODS[f]] for f in FOODS}


def eaten(pid, player=1):
    """Food the player's peasants ate since the game started, by type (bench-bridge eat hook)."""
    row = _counter_row(pid, "food eaten", player, 32)
    return {f: row[GOODS[f]] for f in FOODS}


def tax_receipts(pid, player=1):
    """Tax gold the game paid into the player's treasury since the game started (bench-bridge tax hook)."""
    return _counter_row(pid, "tax receipts", 0, 9)[player]


def bribes_paid(pid, player=1):
    """Bribe gold the game took out of the player's treasury since the game started (bench-bridge bribe hook)."""
    return _counter_row(pid, "bribes paid", 0, 9)[player]


def queue_command(command_type, *params, pid=None, timeout=5):
    """Hand a command to the game's own command queue (bench-bridge picks it up on the next frame).
    It runs when game time next moves, like a click in the UI."""
    pid = pid or game_pid()
    box = mailbox_address(pid)
    for i, v in enumerate((list(params) + [0] * 6)[:6]):
        write_i32(pid, box + 4 + 4 * i, v)
    write_i32(pid, box, command_type)
    wait_for(lambda: i32(pid, box) == 0, timeout, "the game to pick up the command")


def build(name, x, y, pid=None):
    kind, size = BUILDINGS[name]
    queue_command(PLACE_BUILDING, x, y, kind, size, 15, 0, pid=pid)


def save_game(name, pid=None):
    """Save the match as <SAVES_DIR>/<name>.sav with the game's own SAVE command, as its save dialog does
    (bench-bridge fills in the tick and unit hash). Like every command it runs when time next moves."""
    pid = pid or game_pid()
    raw = name.encode("ascii") + b"\0"
    assert len(raw) <= 0xFA and "/" not in name
    with open(f"/proc/{pid}/mem", "r+b") as mem:
        mem.seek(SAVE_NAME)
        mem.write(raw)
    queue_command(SAVE, 0, 0, 0, pid=pid)


def demolish(building_id, uid, pid=None):
    """GCT_DESTROY_BUILDING: the game checks only that uid matches the building; ownership is ours to check."""
    queue_command(DESTROY_BUILDING, building_id, DEMOLISH_REFUND, uid, pid=pid)


def set_tax(level, pid=None):
    queue_command(CHANGE_TAXES, level, pid=pid)


def set_rations(level, pid=None):
    queue_command(CHANGE_RATIONS, level, pid=pid)


def advance(ticks, pid=None, timeout=600):
    """Run exactly `ticks` game ticks. The game must be in a match and paused by the hook."""
    pid = pid or game_pid()
    start = i32(pid, TICK)
    write_i32(pid, target_address(pid), start + ticks)
    write_i32(pid, PAUSED, 0)
    wait_for(lambda: i32(pid, PAUSED) == 1, timeout, f"tick {start + ticks}", every=0.001)  # ~1 ms of ticks
    return i32(pid, TICK)


def read_state(pid=None):
    pid = pid or game_pid()
    with open(f"/proc/{pid}/mem", "rb") as mem:
        def rd(addr):
            mem.seek(addr)
            return int.from_bytes(mem.read(4), "little", signed=True)
        return {"tick": rd(TICK), "paused": bool(rd(PAUSED)), "month": rd(MONTH), "year": rd(YEAR),
                "tax": rd(TAXES), "rations": rd(RATIONS), "popularity": rd(POPULARITY_X100) / 100,
                "population": rd(POPULATION), "housing": rd(HOUSING),
                "stock": {g: rd(STOCK + 4 * i) for g, i in GOODS.items()}}



# ---- bridge backend: same interface as sim.Game, so server.py, the SDK and MCP work unchanged

COSTS = 0x00F98520 + 0x18C7D4  # BuildingsState.buildingCosts: (wood, stone, iron, pitch, gold) per BuildingType
BT_OF = {name: bt for bt, name in BT_NAMES.items()}
RATION_NAMES = ["none", "half", "normal", "extra", "double"]
def _sha256(path):
    import hashlib
    with open(path, "rb") as f:
        return hashlib.sha256(f.read()).hexdigest()


def pins(pid, save):
    """What this run is made of, hashed from the files the game actually uses (start record)."""
    root = f"/proc/{pid}/root"
    module = f"{root}/opt/crusader/ucp/modules/bench-bridge-0.1.0"
    v = dict(re.findall(r"^(\w+): *\"?([^\"\n]*)", open(f"{root}/opt/crusader/ucp/ucp-version.yml").read(), re.M))
    return {"exe_sha256": _sha256(f"{root}/opt/crusader/Stronghold Crusader.exe"),
            "ucp3_version": f"{v['major']}.{v['minor']}.{v['patch']}-{v['sha']}",
            "module_sha256": _sha256(f"{module}/init.lua") + ":" + _sha256(f"{module}/definition.yml"),
            "save_sha256": _sha256(f"{root}{SAVES_DIR}/{save}.sav")}


class Game:
    """One real match driven for the bench. Raises sim.GameError-compatible errors (RealGameError).

    The match is the scenario's save, loaded by name. The tick budget counts from the tick the loaded save
    pauses on; month k is exactly ticks [800(k-1), 800k) of the budget, whatever the game calendar says."""

    def __init__(self, scenario, seed=0):
        self.save = scenario["save"]
        if not 0 < seed < 2**31:
            raise RealGameError("seed must be in 1..2^31-1")
        self.pid = load_save(self.save, speed=scenario.get("speed", 1000), seed=seed)
        self.budget = scenario["tick_budget"]
        self.events, self.game_over, self.finished = [], None, False
        self.start_tick = i32(self.pid, TICK)
        self.gold = self._stock()["gold"]
        self._last_food = delivered(self.pid)
        self._last_eaten = eaten(self.pid)
        self._last_tax = tax_receipts(self.pid)
        self._last_bribes = bribes_paid(self.pid)
        self._months_done = 0
        self._pending = []  # builds queued but not yet seen on the map
        self._pending_demolish = []  # (id, uid) queued but not yet gone

    def pins(self):
        return {**pins(self.pid, self.save), "start_game_tick": self.start_tick}

    @property
    def tick(self):
        return i32(self.pid, TICK) - self.start_tick

    def _stock(self):
        return read_state(self.pid)["stock"]

    def _check(self, cond, msg):
        if self.finished:
            raise RealGameError("the run is over")
        if self.game_over:
            raise RealGameError(f"game over: {self.game_over}")
        if not cond:
            raise RealGameError(msg)

    def _check_budget(self):
        """Commands are refused once the tick budget is spent (they could only run in unscored time)."""
        self._check(self.tick < self.budget, "tick budget exhausted; the run is over for commands")

    def _emit(self, kind, **data):
        self.events.append({"type": kind, "tick": self.tick, **data})

    # commands
    def build(self, building, x, y):
        self._check_budget()
        self._check(building in BUILDINGS and building != "keep",
                    f"unknown building {building!r}; one of {sorted(b for b in BUILDINGS if b != 'keep')}")
        self._check(type(x) is int and type(y) is int, "x and y must be integers")
        err = Terrain(self.pid).site_error(building, x, y)
        self._check(err is None, f"cannot place {building} at ({x},{y}): {err}")
        with open(f"/proc/{self.pid}/mem", "rb") as mem:
            mem.seek(COSTS + BT_OF[building] * 20)
            wood, stone, _, _, gold = struct.unpack("<5i", mem.read(20))
        stock = self._stock()
        self._check(stock["wood"] >= wood and stock["stone"] >= stone and stock["gold"] >= gold,
                    f"{building} needs {wood} wood, {stone} stone, {gold} gold; have {stock['wood']}, {stock['stone']}, {stock['gold']}")
        build(building, x, y, self.pid)
        self._pending.append((building, x, y))
        return {"queued": building, "x": x, "y": y, "note": "placed when game time next moves"}

    def demolish(self, building_id):
        self._check_budget()
        self._check(type(building_id) is int, "building_id must be an integer")
        own = {b["id"]: b for b in buildings(self.pid, Terrain(self.pid)) if b["owner"] == 1}
        b = own.get(building_id)
        self._check(b is not None, f"no building of yours has id {building_id}; see state()['buildings']")
        self._check(b["type"] != "keep", "the keep cannot be demolished")
        demolish(building_id, b["uid"], self.pid)
        self._pending_demolish.append((building_id, b["uid"], b["type"]))
        return {"queued": "demolish", "building_id": building_id, "type": b["type"],
                "note": "removed when game time next moves; part of its cost is refunded"}

    def set_tax(self, level):
        self._check_budget()
        self._check(type(level) is int and -3 <= level <= 8, "tax level must be in -3..8")
        set_tax(level + 3, self.pid)
        return {"tax": level}

    def set_rations(self, level):
        self._check_budget()
        self._check(level in RATION_NAMES, f"rations must be one of {RATION_NAMES}")
        set_rations(RATION_NAMES.index(level), self.pid)
        return {"rations": level}

    def find_sites(self, building, limit=5, near=None):
        self._check(building in BUILDINGS, f"unknown building {building!r}")
        return Terrain(self.pid).find_sites(building, limit, near or (235, 230))

    def trade(self, good, qty):
        raise RealGameError("trading is not supported on the real game yet")

    def recruit(self, unit, count):
        raise RealGameError("recruiting is not supported on the real game yet")

    def move(self, unit_ids, x, y):
        raise RealGameError("unit orders are not supported on the real game yet")

    attack = move

    def advance(self, ticks):
        self._check(type(ticks) is int and 1 <= ticks <= 3000, "ticks must be 1..3000")
        self._check(self.tick < self.budget, "tick budget exhausted")
        self._run(min(ticks, self.budget - self.tick))
        self._resolve_pending()
        return {"tick": self.tick, "ticks_left": self.budget - self.tick, "game_over": self.game_over}

    def finish(self):
        """End of the run (the task's collect hook): play out the rest of the budget with no commands,
        then refuse every command. Returns the end record."""
        if not self.finished:
            self._run(self.budget - self.tick)
            self._resolve_pending()
            self.finished = True
        return {"tick": self.tick, "months": self._months_done, "game_tick": i32(self.pid, TICK),
                "budget": self.budget, "game_over": self.game_over}

    def _run(self, ticks):
        """Advance exactly `ticks`, stopping on every month boundary to close that month."""
        end = self.tick + ticks
        first = self.tick == 0
        while self.tick < end:
            boundary = TICKS_PER_MONTH * (self._months_done + 1)
            advance(min(end, boundary) - self.tick, self.pid)
            if first:
                first = False
                if i32(self.pid, seed_slot_address(self.pid)) != 0:
                    raise RealGameError("the RNG seed was not applied on the first tick")
            if self.tick == boundary:
                self._close_month()

    def _close_month(self):
        st = read_state(self.pid)
        now, ate, tax, bribes = delivered(self.pid), eaten(self.pid), tax_receipts(self.pid), bribes_paid(self.pid)
        produced = {f: now[f] - self._last_food[f] for f in FOODS}
        ate_month = {f: ate[f] - self._last_eaten[f] for f in FOODS}
        tax_month, bribes_month = tax - self._last_tax, bribes - self._last_bribes
        self._last_food, self._last_eaten, self._last_tax, self._last_bribes = now, ate, tax, bribes
        self._months_done += 1
        self._emit("month_end", month=self._months_done, food_produced=float(sum(produced.values())),
                   produced=produced, food_eaten=float(sum(ate_month.values())), eaten=ate_month,
                   tax_receipts=float(tax_month), bribes_paid=float(bribes_month), gold=float(st["stock"]["gold"]), popularity=st["popularity"],
                   population=st["population"], food_stock=float(sum(st["stock"][f] for f in FOODS)),
                   rations=RATION_NAMES[st["rations"]] if 0 <= st["rations"] <= 4 else st["rations"],
                   tax=st["tax"] - 3, game_tick=st["tick"])
        if not self.game_over and st["population"] == 0 and self._months_done >= 3:
            self.game_over = "town abandoned"
            self._emit("game_over", reason=self.game_over)

    def _resolve_pending(self):
        if not self._pending and not self._pending_demolish:
            return
        t = Terrain(self.pid)
        for building, x, y in self._pending:
            i = t.tile(x, y)
            if i is None or t.building[i] <= 0:
                self._emit("build_refused", building=building, x=x, y=y)
        self._pending = []
        left = {(b["id"], b["uid"]) for b in buildings(self.pid, t)}
        for bid, uid, kind in self._pending_demolish:
            if (bid, uid) in left:
                self._emit("demolish_refused", building_id=bid, type=kind)
        self._pending_demolish = []

    # observation
    def state(self):
        st = read_state(self.pid)
        t = Terrain(self.pid)
        return {
            "tick": self.tick, "month": self._months_done, "ticks_per_month": TICKS_PER_MONTH,
            "ticks_left": self.budget - self.tick, "game_over": self.game_over,
            "gold": st["stock"]["gold"], "popularity": st["popularity"], "population": st["population"],
            "housing": st["housing"], "tax": st["tax"] - 3,
            "rations": RATION_NAMES[st["rations"]] if 0 <= st["rations"] <= 4 else st["rations"],
            "stock": st["stock"], "date": {"month": st["month"], "year": st["year"]},
            "buildings": [{k: b[k] for k in ("id", "type", "x", "y")} for b in buildings(self.pid, t) if b["owner"] == 1],
        }

    def ascii_map(self):
        return ascii_map(self.pid)

if __name__ == "__main__":
    if sys.argv[1:2] == ["start"]:
        start_match()
    elif sys.argv[1:2] == ["advance"]:
        advance(int(sys.argv[2]))
    print(json.dumps(read_state()))
