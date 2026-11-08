"""Human-parity play (scenario "parity"): the agent sees and acts roughly as a player at the screen does.

- A camera: the game's own screen footprint (its screen grid, 32 columns x 80 half-rows: 1024 px wide, 640 px above
  the bottom panel) around a centre the agent moves with look(x, y). The bridge tracks it; the game's real view is not
  moved, so results do not depend on it (moving the real view changes campaign games, facts.md).
- On camera: units and enemy buildings (any tile of them on screen) with a health bar (percent, steps of 10, at least
  10 while alive) instead of exact hp. Off camera: only minimap dots, one per 4x4 cell holding soldiers or lords, with
  no ids, types or counts. map() names your own buildings only; other buildings are "B" blocks, as on the minimap.
- What a player has to click on screen must be in view: build, wall, demolish, the target of an attack, the barracks
  or mercenary post to recruit, the market to trade, the keep for taxes, a granary for rations. The soldiers of an
  order must be on screen or in the selection (select(), kept while the camera pans). Refusals name only what the
  agent asked for, never where an off-screen unit or building is.
- Numbers the game does not show are left out: the skirmish score before the end screen, food produced and eaten,
  tax receipts and bribes, army counts, stalled-order diagnoses, siege head counts, idle peasants while the keep (its
  campfire) is off screen. Popularity is the whole number on the game's book.
- The server charges game time per call (parity costs in the scenario); the signed log keeps every field.
"""
import struct

from real_game import (BASE_BUILDINGS, BUILDINGS, MOUNTS, G2_RECRUITS, HIDDEN, MERCENARIES, SIEGE_ENGINES, TENT_SIDE, TUNNEL, Game, RealGameError, Terrain, buildings, game_refuses,
                       i32, units)

VRS = 0x021AEBD8  # ViewportRenderState: view position +0x78/+0x7C (screen px), screen grid +0x4E5E0 (tools/film.py)
MAP_SIZE = 0x1FE7AA4
GRID_START = {0: 8, 6: 0x13A18, 4: 0x27428, 2: 0x3AE38}
VIEW_COLS, VIEW_ROWS = 32, 80  # 1024 px / 32 per column, 640 px above the panel / 8 per grid row
DOT = 4  # minimap cell side in tiles
# month_end fields a player can read off the screen (book, granary, tax and rations panels); the rest are dropped
MONTH_SHOWN = {"type", "tick", "seq", "month", "population", "popularity", "gold", "food_stock", "tax", "rations",
               "lord_alive"}
HIDDEN_EVENTS = {"order_stalled"}


def bar(hp, full):
    """A health bar: percent in steps of 10, never 0 while hp is left."""
    return 0 if hp <= 0 or full <= 0 else max(10, 10 * round(10 * hp / full))


class ParityGame(Game):
    def __init__(self, scenario, seed=0):
        super().__init__(scenario, seed)
        start = GRID_START.get(i32(self.pid, MAP_SIZE), 8)
        with open(f"/proc/{self.pid}/mem", "rb") as mem:
            mem.seek(VRS + 0x4E5E0 + 4 * start)
            grid = struct.unpack("<80200i", mem.read(4 * 80200))
        t = Terrain(self.pid)
        xy = {i: (i - t.row_start[y], y) for y in range(400) for i in range(t.row_lo[y], t.row_hi[y])}  # map tiles only
        self._cell, self._at, i = {}, {}, 0  # tile -> (grid row, col) as focusOnTile walks it; (row, col) -> tile
        for r in range(400):
            for c in range(200 + r % 2):
                if grid[i] in xy:
                    self._cell.setdefault(xy[grid[i]], (r, c))
                    self._at[(r, c)] = xy[grid[i]]
                i += 1
        self._origin = (i32(self.pid, VRS + 0x7C) // 8, i32(self.pid, VRS + 0x78) // 32)  # the game's view at the start
        self._set_view()
        self._full_hp = {}  # unit type -> highest hp seen, a full bar for that type
        self.selection = []  # (id, uid) of the selected soldiers

    def _set_view(self):
        r0, c0 = self._origin
        self.region = {}
        for r in range(r0, r0 + VIEW_ROWS):
            for c in range(c0, c0 + VIEW_COLS):
                if (r, c) in self._at:
                    x, y = self._at[(r, c)]
                    a, b = self.region.get(y, (x, x))
                    self.region[y] = (min(a, x), max(b, x))
        self.tiles = [(x, y) for y, (a, b) in self.region.items() for x in range(a, b + 1)]

    def _in_view(self, x, y, size=1):
        for dy in range(size):
            a, b = self.region.get(y + dy, (1, 0))
            if not (a <= x and x + size - 1 <= b):
                return False
        return True

    def _on_screen_buildings(self, t=None):
        """Ids of the buildings with any tile on screen."""
        t = t or Terrain(self.pid)
        out = set()
        for x, y in self.tiles:
            i = t.tile(x, y)
            if i is not None and t.building[i] > 0:
                out.add(t.building[i])
        return out

    def _need_view(self, x, y, what, size=1):
        self._check(self._in_view(x, y, size), f"{what} at ({x},{y}) is not on screen; look there first")

    def _need_building(self, kinds, what):
        t = Terrain(self.pid)
        own = [b for b in buildings(self.pid, t, self.bt_names) if b["owner"] == 1 and b["type"] in kinds]
        if own:  # none at all: the base command gives its own error
            seen = self._on_screen_buildings(t)
            self._check(any(b["id"] in seen for b in own), f"{what}: your {' or '.join(sorted(kinds))} is not on screen")

    # camera and selection
    def look(self, x, y):
        if not (type(x) is int and type(y) is int and (x, y) in self._cell):  # works after the match too
            raise RealGameError(f"({x},{y}) is off the map")
        r, c = self._cell[(x, y)]
        self._origin = (r - VIEW_ROWS // 2, c - VIEW_COLS // 2)
        self._set_view()
        return self._view_info()

    def _view_info(self):
        r0, c0 = self._origin
        cx, cy = self._at.get((r0 + VIEW_ROWS // 2, c0 + VIEW_COLS // 2), (None, None))
        return {"center": [cx, cy], "rows": [[y, a, b] for y, (a, b) in sorted(self.region.items())]}

    def _own_on_screen(self, live):
        return {u["id"]: u for u in live if u["owner"] == 1 and u["type"] in self.unit_names and self._in_view(u["x"], u["y"])}

    def select(self, unit_ids):
        self._check(isinstance(unit_ids, list) and len(unit_ids) <= 500 and all(type(i) is int for i in unit_ids),
                    "unit_ids must be a list of up to 500 integers")
        mine = self._own_on_screen(units(self.pid))
        for i in unit_ids:
            self._check(i in mine, f"unit {i} is not one of your soldiers on screen")
        self.selection = [(i, mine[i]["uid"]) for i in dict.fromkeys(unit_ids)]
        return {"selected": len(self.selection)}

    def _order_units(self, unit_ids):
        """The soldiers of an order: these ids (each on screen or selected), or the selection when unit_ids is None."""
        live = units(self.pid)
        by_id = {u["id"]: u for u in live}
        selected = [i for i, uid in self.selection if i in by_id and by_id[i]["uid"] == uid]
        if unit_ids is None:
            self._check(selected, "no soldiers selected; select() some on screen first")
            return selected
        if isinstance(unit_ids, list):
            ok = set(self._own_on_screen(live)) | set(selected)
            for i in unit_ids:
                self._check(i in ok, f"unit {i} is not one of your soldiers on screen or selected")
        return unit_ids

    # commands that need their spot or building on screen
    def build(self, building, x, y):
        if building in BUILDINGS and type(x) is int and type(y) is int:
            self._need_view(x, y, building, BUILDINGS[building][1])
        elif (building in self.decorations or (self.level >= 5 and building in MOUNTS)) and type(x) is int and type(y) is int:
            self._need_view(x, y, building)
        return super().build(building, x, y)

    def build_wall(self, x1, y1, x2, y2, kind="wall"):
        if all(type(v) is int for v in (x1, y1, x2, y2)):
            self._need_view(x1, y1, f"the {kind} start")
            self._need_view(x2, y2, f"the {kind} end")
        return super().build_wall(x1, y1, x2, y2, kind)

    def demolish(self, building_id):
        if type(building_id) is int:
            self._check(building_id in self._on_screen_buildings(), f"building {building_id} is not on screen")
        return super().demolish(building_id)

    def set_tax(self, level):
        self._need_building({"keep"}, "taxes are set at the keep")
        return super().set_tax(level)

    def set_rations(self, level):
        self._need_building({"granary"}, "rations are set at a granary")
        return super().set_rations(level)

    def trade(self, good, qty):
        self._need_building({"market"}, "trading is done at the market")
        return super().trade(good, qty)

    def recruit(self, unit, count=1):
        if unit in MERCENARIES:
            self._need_building({"mercenary_post"}, "mercenaries are hired at the mercenary post")
        elif self.level >= 2 and unit in G2_RECRUITS:
            home = {"tunneler": "tunnelers_guild", "monk": "cathedral"}.get(unit, "engineers_guild")
            self._need_building({home}, f"{unit}s are recruited at the {home.replace('_', ' ')}")
        else:
            self._need_building({"barracks"}, "soldiers are recruited at the barracks")
        try:
            return super().recruit(unit, count)
        except RealGameError as e:
            t = Terrain(self.pid)
            keep = next((b["id"] for b in buildings(self.pid, t, self.bt_names) if b["owner"] == 1 and b["type"] == "keep"), None)
            if "idle peasant" in str(e) and keep not in self._on_screen_buildings(t):  # the campfire is off screen
                raise RealGameError("not enough idle peasants at the campfire") from None
            raise

    def move(self, unit_ids, x, y, waypoints=None):  # the destination may be off screen (a click on the minimap)
        return super().move(self._order_units(unit_ids), x, y, waypoints)

    # G2 unit commands: the soldiers on screen or selected, as for move; markers may be off screen (the minimap)
    def set_stance(self, unit_ids, stance):
        return super().set_stance(self._order_units(unit_ids), stance)

    def stop(self, unit_ids):
        return super().stop(self._order_units(unit_ids))

    def disband(self, unit_ids):
        return super().disband(self._order_units(unit_ids))

    def patrol(self, unit_ids, points):
        return super().patrol(self._order_units(unit_ids), points)

    def attack_ground(self, unit_ids, x, y):  # "attack here" is a click on the map, so the spot must be on screen
        ids = self._order_units(unit_ids)
        if type(x) is int and type(y) is int:
            self._need_view(x, y, "the attack spot")
        return super().attack_ground(ids, x, y)

    def attack_wall(self, unit_ids, x, y):  # a click on the wall itself
        ids = self._order_units(unit_ids)
        if type(x) is int and type(y) is int:
            self._need_view(x, y, "the wall")
        return super().attack_wall(ids, x, y)

    def attack(self, unit_ids, target_id=None, building_id=None):
        ids = self._order_units(unit_ids)
        if building_id is not None:
            self._check(type(building_id) is int and building_id in self._on_screen_buildings(),
                        f"building {building_id} is not an enemy building on screen")
        elif type(target_id) is int:
            u = next((u for u in units(self.pid) if u["id"] == target_id), None)
            self._check(u is not None and u["owner"] != 1 and self._in_view(u["x"], u["y"]),
                        f"unit {target_id} is not an enemy soldier on screen")
        return super().attack(ids, target_id, building_id)

    # G3a siege engines: engineers on screen or selected; the tent spot and the engine are clicks on the map
    def build_siege(self, engineer_ids, engine, x, y):
        ids = self._order_units(engineer_ids)
        if type(x) is int and type(y) is int:
            self._need_view(x, y, f"the {engine} tent", TENT_SIDE)
        return super().build_siege(ids, engine, x, y)

    def _engine_on_screen(self, engine_id):
        u = next((u for u in units(self.pid) if u["id"] == engine_id), None) if type(engine_id) is int else None
        if u is not None:
            self._need_view(u["x"], u["y"], f"engine {engine_id}")

    def man(self, engineer_ids, engine_id):
        ids = self._order_units(engineer_ids)
        self._engine_on_screen(engine_id)
        return super().man(ids, engine_id)

    def unman(self, engine_id):
        self._engine_on_screen(engine_id)
        return super().unman(engine_id)

    def buy_ammo(self, engine_id):  # its panel: the engine is selected with a click, so on screen or already selected
        return super().buy_ammo(self._order_units([engine_id])[0] if type(engine_id) is int else engine_id)

    def throw_cow(self, engine_id, x, y):  # its panel (the engine on screen or selected), then a click on the spot
        eid = self._order_units([engine_id])[0] if type(engine_id) is int else engine_id
        if type(x) is int and type(y) is int:
            self._need_view(x, y, "the spot")
        return super().throw_cow(eid, x, y)

    def set_ladder(self, unit_ids, x, y):  # a click on the wall itself
        ids = self._order_units(unit_ids)
        if type(x) is int and type(y) is int:
            self._need_view(x, y, "the wall")
        return super().set_ladder(ids, x, y)

    def dig_tunnel(self, unit_ids, x, y):  # a click on the spot
        ids = self._order_units(unit_ids)
        if type(x) is int and type(y) is int:
            self._need_view(x, y, "the tunnel entrance", TUNNEL[1])
        return super().dig_tunnel(ids, x, y)

    # G4: a building's panel opens with a click on it (on screen); the granary toggles need a granary's panel
    def repair(self, building_id):
        if type(building_id) is int:
            self._check(building_id in self._on_screen_buildings(), f"building {building_id} is not on screen")
        return super().repair(building_id)

    def set_building_active(self, building_id, active):
        if type(building_id) is int:
            self._check(building_id in self._on_screen_buildings(), f"building {building_id} is not on screen")
        return super().set_building_active(building_id, active)

    def set_workshop_product(self, building_id, weapon):
        if type(building_id) is int:
            self._check(building_id in self._on_screen_buildings(), f"building {building_id} is not on screen")
        return super().set_workshop_product(building_id, weapon)

    def set_food_allowed(self, food, allowed):
        self._need_building({"granary"}, "food is allowed at a granary")
        return super().set_food_allowed(food, allowed)

    # G5: a panel opens with a click on the building (on screen); map clicks and drags need their tiles on screen
    # G6: a building's panel opens with a click on it (on screen); the scribe's book and the Allies panel need no view
    def building_info(self, building_id):
        if type(building_id) is int:
            self._check(building_id in self._on_screen_buildings(), f"building {building_id} is not on screen")
        return super().building_info(building_id)

    def set_gate(self, building_id, open):
        if type(building_id) is int:
            self._check(building_id in self._on_screen_buildings(), f"building {building_id} is not on screen")
        return super().set_gate(building_id, open)

    def plan_moat(self, x1, y1, x2, y2, dig=True):  # a drag: both ends on screen
        if all(type(v) is int for v in (x1, y1, x2, y2)):
            self._need_view(x1, y1, "the start of the moat")
            self._need_view(x2, y2, "the end of the moat")
        return super().plan_moat(x1, y1, x2, y2, dig)

    def dig_moat(self, unit_ids, x, y):
        ids = self._order_units(unit_ids)
        if type(x) is int and type(y) is int:
            self._need_view(x, y, "the moat")
        return super().dig_moat(ids, x, y)

    def fill_moat(self, unit_ids, x, y):
        ids = self._order_units(unit_ids)
        if type(x) is int and type(y) is int:
            self._need_view(x, y, "the moat")
        return super().fill_moat(ids, x, y)

    def delete_wall(self, x, y):
        if type(x) is int and type(y) is int:
            self._need_view(x, y, "the wall")
        return super().delete_wall(x, y)

    def light_pitch(self, unit_ids, x, y):
        ids = self._order_units(unit_ids)
        if type(x) is int and type(y) is int:
            self._need_view(x, y, "the pitch ditch")
        return super().light_pitch(ids, x, y)

    def oil_duty(self, engineer_ids, smelter_id):
        ids = self._order_units(engineer_ids)
        if type(smelter_id) is int:
            self._check(smelter_id in self._on_screen_buildings(), f"building {smelter_id} is not on screen")
        return super().oil_duty(ids, smelter_id)

    def pour_oil(self, engineer_ids, x, y):
        ids = self._order_units(engineer_ids)
        if type(x) is int and type(y) is int:
            self._need_view(x, y, "the spot")
        return super().pour_oil(ids, x, y)

    def find_sites(self, building, limit=5, near=None):
        self._check(building in self.building_names or building == "keep" or (self.level >= 3 and building in SIEGE_ENGINES),
                    f"unknown building {building!r}")
        self._check(type(limit) is int and 1 <= limit <= 50, "limit must be 1..50")
        self._check(not self.menu or game_refuses(building, 200, 200, self.pid, menu=True) != HIDDEN,
                    f"cannot build {building}: this mission's build menu does not offer it")
        return Terrain(self.pid).find_sites(building, limit, near or tuple(self._view_info()["center"]), self._taken(),
                                            lambda x, y: game_refuses(building, x, y, self.pid, menu=self.menu) is None, self.region)

    # observation
    def ascii_map(self):
        t = Terrain(self.pid)
        names = {b["id"]: b["type"] for b in buildings(self.pid, t, self.bt_names) if b["owner"] == 1}  # others show as "B"
        return "\n".join("".join(t.char(x, y, names) for x in range(400)) for y in range(400))

    def state(self):
        s = super().state()
        seen = self._on_screen_buildings()
        shown, dots = [], set()
        for u in units(self.pid):
            if u["type"] not in self.unit_names:
                continue
            full = self._full_hp[u["type"]] = max(self._full_hp.get(u["type"], 0), u["hp"])
            if self._in_view(u["x"], u["y"]):
                shown.append({"id": u["id"], "type": self.unit_names[u["type"]], "owner": u["owner"], "x": u["x"], "y": u["y"],
                              "health": bar(u["hp"], full), **self._engine_panel(u)})
            else:
                dots.add((u["x"] // DOT * DOT, u["y"] // DOT * DOT, u["owner"]))
        s["units"] = shown
        s["minimap"] = [list(d) for d in sorted(dots)]
        s["popularity"] = int(s["popularity"])
        s["view"] = self._view_info()
        s["selected"] = len(self.selection)
        keep = next((b for b in s["buildings"] if b["type"] == "keep"), None)
        if not (keep and keep["id"] in seen):
            s.pop("idle_peasants", None)
        s.pop("game_score", None)
        if "enemy" in s:
            s["enemy"] = {
                "lords": [{"owner": l["owner"], "alive": l["alive"],
                           **({k: l[k] for k in ("id", "x", "y")} if "x" in l and self._in_view(l["x"], l["y"]) else {})}
                          for l in s["enemy"]["lords"]],
                "buildings": [{**{k: b[k] for k in ("id", "type", "x", "y", "owner")},
                               **({"health": bar(b["hp"], b["max_hp"])} if b["max_hp"] > 0 else {})}
                              for b in s["enemy"]["buildings"] if b["id"] in seen]}
        return s

    @staticmethod
    def agent_event(e):
        """The part of a logged event a player would see, or None."""
        kind = e.get("type")
        if kind in HIDDEN_EVENTS:
            return None
        if kind == "month_end":
            e = {k: v for k, v in e.items() if k in MONTH_SHOWN}
            if "popularity" in e:
                e["popularity"] = int(e["popularity"])
        elif kind in ("siege_arrived", "siege_defeated"):  # the game's own announcement, not a head count
            e = {k: e[k] for k in ("seq", "type", "tick") if k in e}
        return e
