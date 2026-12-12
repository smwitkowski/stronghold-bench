"""Per-player cameras and bounded, private observations."""
import heapq
import struct
from bisect import bisect_right
from collections import Counter, defaultdict
from itertools import chain, islice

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
                point = xy.get(grid[i])
                i += 1
                if point is not None:
                    position = (r, c)
                    cell.setdefault(point, position)
                    at[position] = point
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
                tile = self._at.get((row, col))
                if tile is None:
                    continue
                tx, ty = tile
                bounds = region.get(ty)
                if bounds is None:
                    region[ty] = tx, tx
                elif tx < bounds[0]:
                    region[ty] = tx, bounds[1]
                elif tx > bounds[1]:
                    region[ty] = bounds[0], tx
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


def _unit_groups(units, *, enemy: bool) -> list[dict]:
    """Group already-visible units by type and 8x8 cell, keeping enemy owners distinct."""
    groups = defaultdict(list)
    for unit in units:
        kind = unit["type"] if enemy else str(unit.get("type", "unknown"))
        owner = unit["owner"] if enemy else None
        x, y = unit.get("x"), unit.get("y")
        # Own units can lack a position; keep them separate from every real cell.
        cell = None
        if enemy or (isinstance(x, int) and isinstance(y, int)):
            cell = (x // 8, y // 8)
        groups[kind, owner, cell].append(unit)

    def sort_key(key):
        kind, owner, cell = key
        return kind, owner, cell or (-1, -1)

    result = []
    for kind, owner, cell in sorted(groups, key=sort_key):
        members = groups[kind, owner, cell]
        count = len(members)
        group = {"type": kind}
        if enemy:
            group["owner"] = owner
        group["count"] = count
        group["x"] = sum(u["x"] for u in members) // count if cell is not None else None
        group["y"] = sum(u["y"] for u in members) // count if cell is not None else None
        group["unit_ids"] = sorted(u["id"] for u in members)
        result.append(group)
    return result


def redact_state(state, player, camera, live_units, live_buildings, unit_names, seen_buildings, full_hp=None, walls=None):
    full_hp = full_hp if full_hp is not None else {}
    out = {k: state[k] for k in OWN_STATE_FIELDS if k in state}
    own = [u for u in state.get("units", []) if u.get("owner") == player]
    enemies = []
    lord_type = next((kind for kind, name in unit_names.items() if name == "lord"), None)
    own_lord_full_hp = full_hp.get(lord_type)
    dots = set()
    for u in live_units:
        if u["type"] not in unit_names or u["owner"] == player:
            continue
        if camera.contains(u["x"], u["y"]):
            full = full_hp[u["type"]] = max(full_hp.get(u["type"], 0), u["hp"])
            enemies.append({"id": u["id"], "type": unit_names[u["type"]], "owner": u["owner"],
                            "x": u["x"], "y": u["y"], "health": bar(u["hp"], full)})
        else:
            dots.add((u["x"] // DOT * DOT, u["y"] // DOT * DOT, u["owner"]))
    own_lord = next((u for u in own if u.get("type") == "lord"), None)
    if own_lord is not None and own_lord.get("hp") is not None:
        maximum = own_lord.get("max_hp", own_lord_full_hp)
        if maximum is not None:
            out["lord_hp"] = own_lord["hp"]
            out["lord_max_hp"] = maximum
    unit_count = len(own) + len(enemies)
    if unit_count > MAX_UNITS:
        counts = Counter((str(u.get("type", "unknown")), u.get("owner")) for u in chain(own, enemies))
        out["units"] = []
        out["unit_summary"] = [{"type": kind, "owner": owner, "count": count}
                               for (kind, owner), count in sorted(counts.items(), key=lambda item: (item[0][0], str(item[0][1])))]
        out["unit_count"] = unit_count
        out["unit_groups"] = _unit_groups((u for u in own if "id" in u), enemy=False)
    else:
        # Only detailed observations expose own unit records; keep them independent of state.
        out["units"] = [dict(u) for u in own]
        out["units"].extend(enemies)
    out["minimap"] = [list(d) for d in sorted(dots)]
    out["view"] = camera.info()
    out["enemy"] = {"buildings": [
        {**{k: b[k] for k in ("id", "type", "x", "y", "owner")},
         **({"health": bar(b["hp"], b["max_hp"])} if b["max_hp"] > 0 else {})}
        for b in live_buildings if b["owner"] != player and b["id"] in seen_buildings]}
    if unit_count > MAX_UNITS:
        enemies.sort(key=lambda u: u.get("type") != "lord")
        out["enemy"]["units"] = enemies[:40]
        out["enemy"]["unit_groups"] = _unit_groups(enemies[40:], enemy=True)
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


def _validate_event_page(since, limit):
    if type(since) is not int or since < 0 or type(limit) is not int or not 1 <= limit <= MAX_EVENTS:
        raise _error(f"since must be non-negative and limit must be 1..{MAX_EVENTS}")


def _event_page(earliest, since, limit):
    page = earliest[:limit]
    return {"events": page, "next_since": page[-1]["seq"] if page else since, "has_more": len(earliest) > limit}


def paginate_log_events(events, player, since=0, limit=50):
    """Read the referee's append-only event list, ordered by log sequence with gaps."""
    _validate_event_page(since, limit)
    start = bisect_right(events, since, key=lambda event: event["seq"])
    visible = (e for i in range(start, len(events)) if (e := redact_event(events[i], player)) is not None)
    return _event_page(list(islice(visible, limit + 1)), since, limit)


def paginate_events(events, player, since=0, limit=50):
    _validate_event_page(since, limit)
    visible = (e for event in events if event.get("seq", 0) > since
               if (e := redact_event(event, player)) is not None)
    # Keep one extra visible event for has_more, even when the input is unordered.
    earliest = heapq.nsmallest(limit + 1, visible, key=lambda e: e["seq"])
    return _event_page(earliest, since, limit)


def ascii_map(terrain, camera, names=None, x0=None, y0=None, x1=None, y1=None):
    if x0 is None and y0 is None and x1 is None and y1 is None:
        cx, cy = camera.info()["center"]
        x0, y0 = cx - DEFAULT_MAP_SIDE // 2, cy - DEFAULT_MAP_SIDE // 2
        x1, y1 = x0 + DEFAULT_MAP_SIDE - 1, y0 + DEFAULT_MAP_SIDE - 1
    elif type(x0) is not int or type(y0) is not int or type(x1) is not int or type(y1) is not int:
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
