"""Per-player cameras and bounded, private observations."""
import struct
from collections import Counter

VRS = 0x021AEBD8
MAP_SIZE = 0x1FE7AA4
GRID_START = {0: 8, 6: 0x13A18, 4: 0x27428, 2: 0x3AE38}
VIEW_COLS, VIEW_ROWS = 32, 80
DOT = 4
MAX_UNITS = 100
MAX_MAP_SIDE = 120
DEFAULT_MAP_SIDE = 81
MAX_EVENTS = 100


def _world():
    try:
        from . import world
    except ImportError:
        import world
    return world


def _error(message):
    try:
        from .errors import GameError
    except ImportError:
        from errors import GameError
    return GameError(message)


def bar(hp, full):
    return 0 if hp <= 0 or full <= 0 else max(10, 10 * round(10 * hp / full))


class Camera:
    def __init__(self, cell, at, center):
        self._cell, self._at = cell, at
        self._origin = (0, 0)
        self.region = {}
        self.look(*center)

    @classmethod
    def from_game(cls, game, center):
        world = _world()
        start = GRID_START.get(world.i32(game.pid, MAP_SIZE), 8)
        with open(f"/proc/{game.pid}/mem", "rb") as mem:
            mem.seek(VRS + 0x4E5E0 + 4 * start)
            grid = struct.unpack("<80200i", mem.read(4 * 80200))
        terrain = world.Terrain(game.pid)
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
            raise _error(f"({x},{y}) is off the map")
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

    def building_ids(self, terrain):
        seen = set()
        for y, (a, b) in self.region.items():
            for x in range(a, b + 1):
                tile = terrain.tile(x, y)
                if tile is not None and terrain.building[tile] > 0:
                    seen.add(terrain.building[tile])
        return seen

    def walls(self, terrain, owners, player):
        world = _world()
        out = []
        for y, (a, b) in sorted(self.region.items()):
            for x in range(a, b + 1):
                tile = terrain.tile(x, y)
                if (tile is not None and terrain.logic[tile] & world.L_WALL
                        and not terrain.logic[tile] & (0x2 | world.L_BUILDING)
                        and not terrain.building[tile] and (owners[tile] & 7) + 1 != player):
                    out.append([x, y, (owners[tile] & 7) + 1,
                                "stairs" if terrain.logic[tile] & world.L_STAIRS else "wall"])
        return out


OWN_STATE_FIELDS = frozenset(("tick", "month", "ticks_per_month", "ticks_left", "game_over", "gold",
                              "popularity", "population", "housing", "tax", "rations", "stock", "date",
                              "buildings", "idle_peasants", "lord_alive", "mission", "peace_ticks_left",
                              "order_cap", "orders_remaining"))


def unit_fields(shown, player):
    """Partition only the records disclosed by this view, before legacy grouping."""
    own = [u for u in shown if u.get("owner") == player]
    enemies = [u for u in shown if u.get("owner") == 3 - player]
    fields = {"self_player": player, "own_units": own, "enemy_units": enemies,
              "own_lord_id": next((u.get("id") for u in own if u.get("type") == "lord"), None)}
    lord = next((u for u in enemies if u.get("type") == "lord"), None)
    if lord is not None:
        fields["enemy_lord_id"] = lord["id"]
    return fields


def redact_state(state, player, camera, live_units, live_buildings, unit_names, seen_buildings, full_hp=None, walls=None):
    full_hp = full_hp if full_hp is not None else {}
    out = {k: state[k] for k in OWN_STATE_FIELDS if k in state}
    shown = [dict(u) for u in state.get("units", []) if u.get("owner") == player]
    lord_type = next((kind for kind, name in unit_names.items() if name == "lord"), None)
    own_lord_full_hp = full_hp.get(lord_type)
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
    # Keep these aliases out of Game.state(), the canonical signed replay snapshot.
    out.update(unit_fields(shown, player))
    own_lord = next((u for u in shown if u.get("owner") == player and u.get("type") == "lord"), None)
    if own_lord is not None and own_lord.get("hp") is not None:
        maximum = own_lord.get("max_hp", own_lord_full_hp)
        if maximum is not None:
            out["lord_hp"] = own_lord["hp"]
            out["lord_max_hp"] = maximum
    if len(shown) > MAX_UNITS:
        counts = Counter((str(u.get("type", "unknown")), u.get("owner")) for u in shown)
        out["units"] = []
        out["unit_summary"] = [{"type": kind, "owner": owner, "count": count}
                               for (kind, owner), count in sorted(counts.items(), key=lambda item: (item[0][0], str(item[0][1])))]
        out["unit_count"] = len(shown)
        groups = {}
        for u in shown:
            if u.get("owner") != player or "id" not in u:
                continue
            kind = str(u.get("type", "unknown"))
            ux, uy = u.get("x"), u.get("y")
            cell = (ux // 8, uy // 8) if isinstance(ux, int) and isinstance(uy, int) else (None, None)
            bucket = groups.setdefault((kind, cell), {"type": kind, "ids": [], "xs": [], "ys": []})
            bucket["ids"].append(u["id"])
            if isinstance(ux, int) and isinstance(uy, int):
                bucket["xs"].append(ux)
                bucket["ys"].append(uy)
        out["unit_groups"] = [
            {
                "type": b["type"],
                "count": len(b["ids"]),
                "x": sum(b["xs"]) // len(b["xs"]) if b["xs"] else None,
                "y": sum(b["ys"]) // len(b["ys"]) if b["ys"] else None,
                "unit_ids": sorted(b["ids"]),
            }
            for _, b in sorted(groups.items(), key=lambda item: (item[0][0], -1 if item[0][1][0] is None else item[0][1][0], -1 if item[0][1][1] is None else item[0][1][1]))
        ]
    else:
        out["units"] = shown
    out["minimap"] = [list(d) for d in sorted(dots)]
    out["view"] = camera.info()
    out["enemy"] = {"buildings": [
        {**{k: b[k] for k in ("id", "type", "x", "y", "owner")},
         **({"health": bar(b["hp"], b["max_hp"])} if b["max_hp"] > 0 else {})}
        for b in live_buildings if b["owner"] != player and b["id"] in seen_buildings]}
    if len(shown) > MAX_UNITS:
        enemies = [u for u in shown if u.get("owner") != player]
        enemies.sort(key=lambda u: u.get("type") != "lord")
        out["enemy"]["units"] = enemies[:40]
        groups = {}
        for u in enemies[40:]:
            key = (u["type"], u["owner"], u["x"] // 8, u["y"] // 8)
            bucket = groups.setdefault(key, {"type": u["type"], "owner": u["owner"],
                                             "ids": [], "xs": [], "ys": []})
            bucket["ids"].append(u["id"])
            bucket["xs"].append(u["x"])
            bucket["ys"].append(u["y"])
        out["enemy"]["unit_groups"] = [
            {"type": b["type"], "owner": b["owner"], "count": len(b["ids"]),
             "x": sum(b["xs"]) // len(b["xs"]), "y": sum(b["ys"]) // len(b["ys"]),
             "unit_ids": sorted(b["ids"])}
            for _, b in sorted(groups.items())
        ]
    if walls is not None:
        out["enemy"]["walls"] = walls
    return out


def redact_event(event, player):
    if event.get("player") != player:
        return None
    allowed = {"seq", "type", "tick", "player"}
    if event.get("type") == "month_end":
        allowed |= {"month", "population", "popularity", "gold", "food_stock", "tax", "rations", "lord_alive"}
    elif event.get("type") in {"build_refused", "demolish_refused"}:
        allowed |= {"building", "building_id", "x", "y", "tiles", "built", "reason"}
    elif event.get("type") == "match_alert":
        allowed.add("text")
    elif event.get("type") == "trade_refused":
        allowed |= {"good", "qty", "completed", "lots", "reason"}
    elif event.get("type") in {"order_stalled", "unreachable_target"}:
        allowed |= {"unit_ids", "units", "target_id", "building_id", "x", "y", "reason"}
    elif event.get("type") not in {"lord_died", "siege_arrived", "siege_defeated", "granary_empty"}:
        return None
    return {k: v for k, v in event.items() if k in allowed}


def paginate_events(events, player, since=0, limit=50):
    if type(since) is not int or since < 0 or type(limit) is not int or not 1 <= limit <= MAX_EVENTS:
        raise _error(f"since must be non-negative and limit must be 1..{MAX_EVENTS}")
    visible = [e for event in events if event.get("seq", 0) > since
               if (e := redact_event(event, player)) is not None]
    visible.sort(key=lambda e: e["seq"])
    page = visible[:limit]
    return {"events": page, "next_since": page[-1]["seq"] if page else since, "has_more": len(visible) > limit}


def ascii_map(terrain, camera, names=None, x0=None, y0=None, x1=None, y1=None):
    bounds = (x0, y0, x1, y1)
    if all(v is None for v in bounds):
        cx, cy = camera.info()["center"]
        x0, y0 = cx - DEFAULT_MAP_SIDE // 2, cy - DEFAULT_MAP_SIDE // 2
        x1, y1 = x0 + DEFAULT_MAP_SIDE - 1, y0 + DEFAULT_MAP_SIDE - 1
    elif any(type(v) is not int for v in bounds):
        raise _error("supply all four integer map bounds")
    if x1 < x0 or y1 < y0:
        raise _error("map bounds are reversed")
    x0, y0 = max(0, min(399, x0)), max(0, min(399, y0))
    x1, y1 = min(399, x1, x0 + MAX_MAP_SIDE - 1), min(399, y1, y0 + MAX_MAP_SIDE - 1)
    return "\n".join("".join(terrain.char(x, y, names or {}, view_version=2)
                             for x in range(x0, x1 + 1)) for y in range(y0, y1 + 1))


class ViewRedactor:
    def __init__(self, player, camera):
        self.player, self.camera, self.full_hp = player, camera, {}

    def state(self, state, live_units, live_buildings, unit_names, seen_buildings, walls=None):
        return redact_state(state, self.player, self.camera, live_units, live_buildings,
                            unit_names, seen_buildings, self.full_hp, walls)

    def events(self, events, since=0, limit=50):
        return paginate_events(events, self.player, since, limit)

    def ascii_map(self, terrain, names=None, x0=None, y0=None, x1=None, y1=None):
        return ascii_map(terrain, self.camera, names, x0, y0, x1, y1)
