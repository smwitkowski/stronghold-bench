"""Per-player virtual cameras and observation filtering for referee matches.

The camera uses the same game screen grid as parity mode, but never moves the
actual game viewport. Each player must have a separate Camera instance.
"""
import struct

from parity import DOT, GRID_START, MAP_SIZE, VIEW_COLS, VIEW_ROWS, VRS, bar
from real_game import L_BUILDING, L_STAIRS, L_WALL, N_TILES, TMS, WALL_OWNER, RealGameError, Terrain, buildings, i32, units


class Camera:
    def __init__(self, cell, at, center):
        self._cell, self._at = cell, at
        self._origin = (0, 0)
        self.region = {}
        self.look(*center)

    @classmethod
    def from_game(cls, game, center):
        start = GRID_START.get(i32(game.pid, MAP_SIZE), 8)
        with open(f"/proc/{game.pid}/mem", "rb") as mem:
            mem.seek(VRS + 0x4E5E0 + 4 * start)
            grid = struct.unpack("<80200i", mem.read(4 * 80200))
        terrain = Terrain(game.pid)
        xy = {i: (i - terrain.row_start[y], y) for y in range(400)
              for i in range(terrain.row_lo[y], terrain.row_hi[y])}
        cell, at, i = {}, {}, 0
        for r in range(400):
            for c in range(200 + r % 2):
                if grid[i] in xy:
                    cell.setdefault(xy[grid[i]], (r, c))
                    at[(r, c)] = xy[grid[i]]
                i += 1
        return cls(cell, at, center)

    def look(self, x, y):
        if type(x) is not int or type(y) is not int or (x, y) not in self._cell:
            raise RealGameError(f"({x},{y}) is off the map")
        r, c = self._cell[(x, y)]
        self._origin = (r - VIEW_ROWS // 2, c - VIEW_COLS // 2)
        region = {}
        r0, c0 = self._origin
        for row in range(r0, r0 + VIEW_ROWS):
            for col in range(c0, c0 + VIEW_COLS):
                if (row, col) in self._at:
                    tx, ty = self._at[(row, col)]
                    a, b = region.get(ty, (tx, tx))
                    region[ty] = min(a, tx), max(b, tx)
        self.region = region
        return self.info()

    def contains(self, x, y):
        a, b = self.region.get(y, (1, 0))
        return a <= x <= b

    def info(self):
        r, c = self._origin
        return {"center": list(self._at.get((r + VIEW_ROWS // 2, c + VIEW_COLS // 2), (None, None))),
                "rows": [[y, a, b] for y, (a, b) in sorted(self.region.items())]}

    def walls(self, terrain, owners, player):
        """mvm-castle: other players' wall and stair tiles inside the camera, as [x, y, owner, "wall" | "stairs"]."""
        out = []
        for y, (a, b) in sorted(self.region.items()):
            for x in range(a, b + 1):
                tile = terrain.tile(x, y)
                if (tile is not None and terrain.logic[tile] & L_WALL
                        and not terrain.logic[tile] & (0x2 | L_BUILDING) and not terrain.building[tile]
                        and (owners[tile] & 7) + 1 != player):
                    out.append([x, y, (owners[tile] & 7) + 1, "stairs" if terrain.logic[tile] & L_STAIRS else "wall"])
        return out

    def building_ids(self, terrain):
        seen = set()
        for y, (a, b) in self.region.items():
            for x in range(a, b + 1):
                tile = terrain.tile(x, y)
                if tile is not None and terrain.building[tile] > 0:
                    seen.add(terrain.building[tile])
        return seen


# Game.state contains P1-centric enemy/allies fields; never forward those fields.
OWN_STATE_FIELDS = frozenset(("tick", "month", "ticks_per_month", "ticks_left", "game_over", "gold",
                              "popularity", "population", "housing", "tax", "rations", "stock", "date",
                              "buildings", "idle_peasants", "lord_alive", "mission"))


def redact_state(state, player, camera, live_units, live_buildings, unit_names, seen_buildings, full_hp=None, walls=None):
    """Filter a Game.state(player) and raw game entities for one player's camera.

    full_hp is an optional private per-camera dictionary used to estimate bars,
    matching parity's observed-maximum convention. Input objects are not modified.
    """
    full_hp = full_hp if full_hp is not None else {}
    out = {k: state[k] for k in OWN_STATE_FIELDS if k in state}
    shown = [dict(u) for u in state.get("units", []) if u.get("owner") == player]
    dots = set()
    for u in live_units:
        if u["type"] not in unit_names or u["owner"] == player:
            continue
        if camera.contains(u["x"], u["y"]):
            full = full_hp[u["type"]] = max(full_hp.get(u["type"], 0), u["hp"])
            shown.append({"id": u["id"], "type": unit_names[u["type"]], "owner": u["owner"],
                          "x": u["x"], "y": u["y"], "health": bar(u["hp"], full)})
        else:
            dots.add((u["x"] // DOT * DOT, u["y"] // DOT * DOT, u["owner"]))
    out["units"] = shown
    out["minimap"] = [list(d) for d in sorted(dots)]
    out["view"] = camera.info()
    out["enemy"] = {"buildings": [
        {**{k: b[k] for k in ("id", "type", "x", "y", "owner")},
         **({"health": bar(b["hp"], b["max_hp"])} if b["max_hp"] > 0 else {})}
        for b in live_buildings if b["owner"] != player and b["id"] in seen_buildings]}
    if walls is not None:
        out["enemy"]["walls"] = walls
    return out


def game_state(game, player, camera, full_hp=None):
    """Read and filter real game memory. Call only while the game is paused."""
    terrain = Terrain(game.pid)
    walls = None
    if game.level >= 5:  # mvm-castle: castle scenarios also show enemy walls inside the camera (older ones unchanged)
        with open(f"/proc/{game.pid}/mem", "rb") as mem:
            mem.seek(TMS + WALL_OWNER)
            walls = camera.walls(terrain, mem.read(N_TILES), player)
    return redact_state(game.state(player=player), player, camera, units(game.pid),
                        buildings(game.pid, terrain, game.bt_names), game.unit_names,
                        camera.building_ids(terrain), full_hp, walls)


def look_result(camera, live_units, live_buildings, unit_names, seen_buildings, full_hp=None):
    """Return only objects visible in the current camera, with parity health bars."""
    full_hp = full_hp if full_hp is not None else {}
    shown = []
    for u in live_units:
        if u["type"] not in unit_names or not camera.contains(u["x"], u["y"]):
            continue
        full = full_hp[u["type"]] = max(full_hp.get(u["type"], 0), u["hp"])
        shown.append({"id": u["id"], "type": unit_names[u["type"]], "owner": u["owner"],
                      "x": u["x"], "y": u["y"], "health": bar(u["hp"], full)})
    visible_buildings = [
        {**{k: b[k] for k in ("id", "type", "x", "y", "owner")},
         **({"health": bar(b["hp"], b["max_hp"])} if b["max_hp"] > 0 else {})}
        for b in live_buildings if b["id"] in seen_buildings]
    return {"center": camera.info()["center"], "units": shown, "buildings": visible_buildings}


def game_look(game, camera, x, y, full_hp=None):
    """Move one virtual camera and return its filtered visible objects while paused."""
    camera.look(x, y)
    terrain = Terrain(game.pid)
    return look_result(camera, units(game.pid), buildings(game.pid, terrain, game.bt_names),
                       game.unit_names, camera.building_ids(terrain), full_hp)


def game_map(game, player):
    """Render terrain and anonymous other-player buildings, as in parity mode.

    The terrain renderer never includes units. Supplying names only for the
    caller's buildings leaves every other building as an anonymous B tile.
    Call only while the game is paused.
    """
    terrain = Terrain(game.pid)
    names = {b["id"]: b["type"] for b in buildings(game.pid, terrain, game.bt_names)
             if b["owner"] == player}
    char = (lambda x, y: terrain.char(x, y, names, view_version=2)) if getattr(game, "view_version", 1) == 2 else (lambda x, y: terrain.char(x, y, names))
    return "\n".join("".join(char(x, y) for x in range(400))
                     for y in range(400))


# Events are player-private unless explicitly tagged. Legacy game events are
# generally P1-centric, so untagged events must not be forwarded as own data.
def redact_event(event, player):
    """Return safe event data for its explicitly tagged owner, or None."""
    if event.get("player") != player:
        return None
    allowed = {"seq", "type", "tick", "player"}
    if event.get("type") == "month_end":
        allowed |= {"month", "population", "popularity", "gold", "food_stock", "tax", "rations", "lord_alive"}
    elif event.get("type") in {"build_refused", "demolish_refused"}:
        allowed |= {"building", "building_id", "x", "y", "tiles", "built", "reason"}
    elif event.get("type") == "trade_refused":
        allowed |= {"good", "qty", "completed", "lots", "reason"}
    elif event.get("type") not in {"lord_died", "siege_arrived", "siege_defeated", "granary_empty"}:
        return None
    return {k: v for k, v in event.items() if k in allowed}
