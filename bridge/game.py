"""Paused lockstep game commands and their deterministic turn state."""
import copy
import math
from dataclasses import dataclass, field
from types import MappingProxyType

try:
    from . import rpc_timing, view
    from .memory import *
    from .world import Terrain, buildings, units, idle_peasants, read_state, skirmish_score, lord_alive, lord
    from .loader import load_save
except ImportError:
    import rpc_timing, view
    from memory import *
    from world import Terrain, buildings, units, idle_peasants, read_state, skirmish_score, lord_alive, lord
    from loader import load_save

@dataclass(frozen=True)
class TurnSnapshot:
    """The game state captured at the beginning of a paused turn."""
    stock: object
    peasants: object
    horses: object
    wall_carry: object
    terrain: object
    units: tuple
    buildings: tuple
    base_buildings: tuple


@dataclass
class ReservationOverlay:
    """Promises made by accepted orders while the game is paused."""
    resources: dict = field(default_factory=dict)
    tiles: list = field(default_factory=list)
    walls: list = field(default_factory=list)


class EffectBuffer:
    """Deferred game effects, dispatched in buffer order: submission order unless order_by_seat() reorders them.

    While the referee runs one seat's order it sets `tag` to (seat, input_seq), and every effect appended then
    carries it. Effects appended with no tag (match setup, e.g. loader.equalize_start) are not seat-attributable."""
    def __init__(self):
        self.effects = []
        self.tag = None
        self.attempted = []  # tags of the effects the last flush() dispatched or tried to, in order

    def append(self, fn, *args, **kwargs):
        self.effects.append((fn, args, kwargs, self.tag))

    def order_by_seat(self, seats):
        """Stable reorder: untagged effects first, then each seat's effects in `seats` order, each seat's own order kept.

        Untagged effects go first because they come from outside any seat's turn (setup, flushed before play), so
        no seat's order can have been placed ahead of them, and putting them first never depends on the slice."""
        rank = {seat: i + 1 for i, seat in enumerate(seats)}
        self.effects.sort(key=lambda effect: 0 if effect[3] is None else rank[effect[3][0]])

    def discard(self, drop):
        """Drop, in place, every effect whose tag satisfies drop(tag), before the flush (a contested seat's orders)."""
        self.effects[:] = [effect for effect in self.effects if not drop(effect[3])]

    def flush(self):
        self.attempted = []
        while self.effects:
            fn, args, kwargs, tag = self.effects.pop(0)
            self.attempted.append(tag)
            args = tuple(arg.resolve() if isinstance(arg, _DeferredSelection) else arg for arg in args)
            fn(*args, **kwargs)


class _DeferredSelection:
    def __init__(self, ids, pid, player):
        self.ids, self.pid, self.player = ids, pid, player
        self.value = None

    def resolve(self):
        if self.value is None:
            self.value = select(self.ids, self.pid, player=self.player)
        return self.value


class Game:
    """One real match driven for the bench. Raises sim.GameError-compatible errors (RealGameError).

    The match is the scenario's save, loaded by name. The tick budget counts from the tick the loaded save
    pauses on; month k is exactly ticks [800(k-1), 800k) of the budget, whatever the game calendar says."""

    def _effect(self, fn, *args, **kwargs):
        if getattr(self, "_mvm_paused", False):
            self.effect_buffer.append(fn, *args, **kwargs)
        else:
            fn(*args, **kwargs)

    def _queue_command(self, *args, **kwargs):
        self._effect(queue_command, *args, **kwargs)

    def _ui_write(self, *args, **kwargs):
        self._effect(ui_write, *args, **kwargs)

    def _select(self, unit_ids, player):
        if not getattr(self, "_mvm_paused", False):
            return select(unit_ids, self.pid, player=player)
        return _DeferredSelection(tuple(unit_ids), self.pid, player)

    def flush_deferred_effects(self):
        """Dispatch accepted MVM effects in order immediately before time moves."""
        if self._mvm_trade_pending:
            self._mvm_trade_before = trade_counters(self.pid)
        self.effect_buffer.flush()

    def __init__(self, scenario, seed=0, *, pid=None):
        scenario = dict(scenario)
        scenario["mvm"] = scenario.get("mvm", {**scenario, "view_version": 2})
        scenario["sdk_level"] = 5
        scenario["availability"] = True
        self.view_version = scenario.get("mvm", {}).get("view_version", 2)
        self.save = scenario["save"]
        if not 0 < seed < 2**31:
            raise RealGameError("seed must be in 1..2^31-1")
        speed = int(os.environ["BENCH_SPEED"]) if os.environ.get("BENCH_SPEED") else scenario.get("speed", 1000)
        self.pid = pid if pid is not None else load_save(self.save, speed=speed, seed=seed)
        self.budget = scenario.get("tick_budget")
        self.realtime = scenario.get("realtime")  # {"speed": game speed}: time runs on its own (rt_begin / rt_step)
        self.rt_stop = False  # the clock stops here and finish() fast-forwards the rest
        self.rt_runout = False  # the agent is done: commands are refused, the clock keeps real speed while things change
        self._rt_quiet = []  # run-out months: (army, enemy army, enemy lords' hp) at each month end
        self.events, self.game_over, self.finished = [], None, False
        self.start_tick = i32(self.pid, TICK)
        self.saved_tick = self.start_tick
        self.gold = self._stock()["gold"]
        self._last_food = delivered(self.pid)
        self._last_eaten = eaten(self.pid)
        self._last_tax = tax_receipts(self.pid)
        self._last_bribes = bribes_paid(self.pid)
        self._months_done = 0
        self._pending = []  # builds queued but not yet seen on the map
        self._pending_demolish = []  # (id, uid) queued but not yet gone
        self.reservations = ReservationOverlay()
        self._reserved = self.reservations.resources
        self.effect_buffer = EffectBuffer()
        self._deferred_effects = self.effect_buffer.effects
        self._toggle_overlay = {}
        self._mvm_trade_pending = []
        self._mvm_paused = "mvm" in scenario and not self.realtime
        self.lord_uid = i32(self.pid, LORD_UID)  # the run's lord; a respawned lord is a new unit, not this one
        self.lord_died = False
        self.siege = scenario.get("siege")
        self.siege_state = None  # None -> "arrived" -> "defeated"
        self.check_every = scenario.get("check_every")  # watch the lord and the siege on this tick grid
        # Skirmish: every other player with a lord at the start is an enemy (a CPU lord); their starting lords are tracked
        # like ours. Only skirmish scenarios add the enemy fields to month_end, so earlier tasks' records do not change.
        self.skirmish = bool(scenario.get("skirmish"))
        # Built-in missions (trail-1, campaign-1): the game decides the end; the bridge reports it (match_end).
        self.mission = scenario.get("mission")
        self.vs_ai = True  # both seats' lords are tracked in every lockstep match
        # A mission's allied computer lords (scenario "allies", e.g. trail-3's Lionheart) are on our side: they are left
        # out of the enemy lords, army and buildings, listed under state()["allies"], and cannot be attacked.
        self.allies = set(scenario.get("allies", []))
        # Availability gate (G1 S2): refuse what this map's menus do not offer, as the UI does; the game itself does not.
        # Opt-in ("availability": true) so every older task version stays frozen; its -v2 versions turn it on. Hidden on
        # shipped maps: the hunter's post on every skirmish and trail 1-8 map (an AI match), 27 buildings on campaign-1.
        self.menu = bool(scenario.get("availability"))
        # SDK parity level (docs/sdk-parity-program.md): 2 adds G2's unit commands, guilds, stables, cathedral, apothecary
        # and their recruits, with the UI's refusals (guild, cathedral, horse). Older tasks (no key) stay exactly as they were.
        self.level = scenario.get("sdk_level", 1)
        self.bt_names = {**BT_NAMES, **G2_BT, **(G4_BT if self.level >= 4 else {}), **(G5_BT if self.level >= 5 else {})} \
            if self.level >= 2 else BT_NAMES
        offered = BUILDINGS if self.level >= 5 else G4_OFFERED if self.level >= 4 else G3_BUILDINGS if self.level >= 2 else BASE_BUILDINGS
        self.wall_kinds = G5_WALL_KINDS if self.level >= 5 else WALL_KINDS
        self.building_names = sorted(b for b in offered if b != "keep")
        # Level 4 (G4): flags and heads on spikes go on top of your walls and towers through build() too
        self.decorations = {**DECORATIONS, "brazier": BRAZIER} if self.level >= 5 else DECORATIONS if self.level >= 4 else {}
        # Level 3 (G3a) lists siege engines as units and lets move/attack order them; below it they stay invisible, so an
        # enemy's engines cannot change what older tasks show.
        self.engine_names = {**ENGINE_NAMES, **(MOUNTED_ENGINES if self.level >= 5 else {})}
        self.unit_names = {**UNIT_NAMES, **self.engine_names} if self.level >= 3 else UNIT_NAMES
        self._snapshot_stock()
        lords = {p: i32(self.pid, LORD_UID + STRIDE * (p - 1)) for p in range(2, 9)
                 if self.vs_ai and i32(self.pid, LORD_ID + STRIDE * (p - 1)) > 0
                 and lord_alive(self.pid, i32(self.pid, LORD_UID + STRIDE * (p - 1)), player=p)}
        self.enemy_lords = {p: uid for p, uid in lords.items() if p not in self.allies}
        self.ally_lords = {p: uid for p, uid in lords.items() if p in self.allies}
        self._orders = []  # missions: open move/attack orders, checked for ones the game dropped (_check_orders)
        self._slice_attacks = []
        self.enemy_lords_died = set()
        self._pending_walls = []  # (kind, tiles, player) queued but not yet seen on the map
        self.reservations.tiles = self._pending
        self.reservations.walls = self._pending_walls
        self.match_over = False  # skirmish: the game ended the match (its "Greatest Lord" screen); time stops there
        if self.siege:
            self._author_invasion(self.siege)

    def _author_invasion(self, siege):
        """Write the scenario's attack as one of the game's own invasion events (type 1), so the game spawns it
        for player invader + 2 at signpost `point` at the game-month edge inside task month `month`, and its
        attack-wave logic leads it. Done while paused before the first tick, so every run sees the same event."""
        counts = [0] * 24
        for name, n in siege["units"].items():
            counts[INVASION_SLOT[name]] = n
        n_events = i32(self.pid, EVENT_COUNT)
        when = i32(self.pid, YEAR) * 12 + i32(self.pid, MONTH) + siege["month"]  # the load pauses before its month edge
        ev = EVENTS + n_events * EVENT_SIZE
        with open(f"/proc/{self.pid}/mem", "r+b") as mem:
            for off, data in ((0, struct.pack("<iiihh", when % 12, when // 12, 1, 0, 0)),
                              (0x14, struct.pack("<24i", *counts)), (0x78, struct.pack("<i", siege["point"])),
                              (0x84, struct.pack("<i", siege.get("invader", 0)))):
                mem.seek(ev + off)
                mem.write(data)
        write_i32(self.pid, EVENT_COUNT, n_events + 1)

    def pins(self):
        return {**pins(self.pid, self.save), "start_game_tick": self.start_tick}

    @property
    def tick(self):
        return i32(self.pid, TICK) - self.start_tick

    def _stock(self, player=1):
        return read_state(self.pid, player=player)["stock"]

    def _snapshot_stock(self):
        # Both commanding seats are captured before either can queue an order.
        if not self.realtime:
            self._stock_snapshot = {player: dict(self._stock(player)) for player in (1, 2)}
            self._peasants_snapshot = {player: idle_peasants(self.pid, player=player) for player in (1, 2)}
            self._horses_snapshot = {player: i32(self.pid, HORSES + STRIDE * (player - 1)) & 0xFFFF
                                     for player in (1, 2)}
            self._wall_carry = {player: i32(self.pid, HALF_STONE + STRIDE * (player - 1)) for player in (1, 2)}
            self._wall_sim = {}
            if getattr(self, "_mvm_paused", False):
                self._terrain_snapshot = Terrain(self.pid)
                self._units_snapshot = units(self.pid)
                self._buildings_snapshot = buildings(self.pid, self._terrain_snapshot, self.bt_names)
                self._base_buildings_snapshot = buildings(self.pid, self._terrain_snapshot)
                self.turn_snapshot = TurnSnapshot(
                    MappingProxyType({p: MappingProxyType(dict(v)) for p, v in self._stock_snapshot.items()}),
                    MappingProxyType(dict(self._peasants_snapshot)), MappingProxyType(dict(self._horses_snapshot)),
                    MappingProxyType(dict(self._wall_carry)), self._terrain_snapshot,
                    tuple(MappingProxyType(dict(u)) for u in self._units_snapshot),
                    tuple(MappingProxyType(dict(b)) for b in self._buildings_snapshot),
                    tuple(MappingProxyType(dict(b)) for b in self._base_buildings_snapshot))

    def _check_units(self):
        return self._units_snapshot if getattr(self, "_mvm_paused", False) else units(self.pid)

    def _check_buildings(self, base=False):
        if getattr(self, "_mvm_paused", False):
            return self._base_buildings_snapshot if base else self._buildings_snapshot
        return buildings(self.pid, Terrain(self.pid), None if base else self.bt_names)

    def _check_terrain(self):
        return self._terrain_snapshot if getattr(self, "_mvm_paused", False) else Terrain(self.pid)

    def _check_stock(self, player=1):
        return self._stock(player) if self.realtime else self._stock_snapshot[player]

    def _check_peasants(self, player):
        return idle_peasants(self.pid, player=player) if self.realtime else self._peasants_snapshot[player]

    def _check_horses(self, player):
        return (i32(self.pid, HORSES + STRIDE * (player - 1)) & 0xFFFF) if self.realtime else self._horses_snapshot[player]

    def _available_stock(self, player=1):
        stock = self._check_stock(player)
        reserved = self._reserved.get(player, {}) if not self.realtime else {}
        return {good: amount - reserved.get(good, 0) for good, amount in stock.items()}

    def _reserve_stock(self, player, **costs):
        if not self.realtime:
            res = self._reserved.setdefault(player, {})
            for good, amount in costs.items():
                res[good] = res.get(good, 0) + amount

    def _check(self, cond, msg):
        if self.finished or self.rt_runout:
            raise RealGameError("the run is over")
        if self.game_over:
            raise RealGameError(f"game over: {self.game_over}")
        if not cond:
            raise RealGameError(msg)

    def _check_budget(self):
        """Commands are refused once the tick budget is spent (they could only run in unscored time)."""
        if self.budget is not None:
            self._check(self.tick < self.budget, "tick budget exhausted; the run is over for commands")

    def _emit(self, kind, **data):
        self.events.append({"type": kind, "tick": self.tick, **data})

    # commands
    def build(self, building, x, y, player=1):
        self._check_budget()
        if building in self.decorations:
            return self._decorate(building, x, y, player=player)
        if self.level >= 5 and building in MOUNTS:
            return self._mount(building, x, y, player=player)
        self._check(building in self.building_names, f"unknown building {building!r}; one of {self.building_names}")
        self._check(type(x) is int and type(y) is int, "x and y must be integers")
        err = self._check_terrain().site_error(building, x, y, (self._taken(building, player) if getattr(self, "_mvm_paused", False) else self._taken()))
        self._check(err is None, f"cannot place {building} at ({x},{y}): {err}")
        reason = game_refuses(building, x, y, self.pid, menu=self.menu, player=player)
        self._check(reason != HIDDEN, f"cannot build {building}: this mission's build menu does not offer it")
        self._check(reason is None, f"cannot place {building} at ({x},{y}): the game refuses it ({place_reason(reason)})")
        with open(f"/proc/{self.pid}/mem", "rb") as mem:
            mem.seek(COSTS + BT_OF[building] * 20)
            wood, stone, iron, pitch, gold = struct.unpack("<5i", mem.read(20))
        stock = self._available_stock(player)
        if self.level >= 5:  # the oil smelter takes iron and a pitch ditch pitch (the cost table's other columns)
            self._check(stock["iron"] >= iron and stock["pitch"] >= pitch,
                        f"{building} needs {iron} iron and {pitch} pitch; have {stock['iron']}, {stock['pitch']}")
        self._check(stock["wood"] >= wood and stock["stone"] >= stone and stock["gold"] >= gold,
                    f"{building} needs {wood} wood, {stone} stone, {gold} gold; have {stock['wood']}, {stock['stone']}, {stock['gold']}")
        mapper = BUILDINGS[building][0]
        p4 = GATEHOUSE_P4[mapper] if self.level >= 5 and mapper in GATEHOUSE_P4 else 15
        if self.level >= 5 and building == "drawbridge":
            game_call(DRAWBRIDGE_SIDE, TMS, x, y, pid=self.pid)
            self._check(i32(self.pid, DB_REFUSED) == 0,
                        f"a drawbridge goes in front of the gate of one of your gatehouses; ({x},{y}) is not such a spot")
            p4 = i32(self.pid, DB_SIDE)
        self._effect(build, building, x, y, self.pid, p4, player=player)
        self._reserve_stock(player, wood=wood, stone=stone, gold=gold, **({"iron": iron, "pitch": pitch} if self.level >= 5 else {}))
        self._pending.append((building, x, y, player))
        return {"queued": building, "x": x, "y": y, "note": "placed when game time next moves"}

    def demolish(self, building_id, player=1):
        self._check_budget()
        self._check(type(building_id) is int, "building_id must be an integer")
        own = {b["id"]: b for b in self._check_buildings() if b["owner"] == player}
        b = own.get(building_id)
        self._check(b is not None, f"no building of yours has id {building_id}; see state()['buildings']")
        self._check(b["type"] != "keep", "the keep cannot be demolished")
        self._effect(demolish, building_id, b["uid"], self.pid, player=player)
        self._pending_demolish.append((building_id, b["uid"], b["type"]))
        return {"queued": "demolish", "building_id": building_id, "type": b["type"],
                "note": "removed when game time next moves; part of its cost is refunded"}

    def set_tax(self, level, player=1):
        self._check_budget()
        self._check(type(level) is int and -3 <= level <= 8, "tax level must be in -3..8")
        self._effect(set_tax, level + 3, self.pid, player=player)
        return {"tax": level}

    # G4 (sdk_level >= 4; docs/re-findings-economy.md): flags and heads, and the building and granary panels' buttons
    def _decorate(self, name, x, y, queue=True, player=1):
        """A flag or heads-on-spikes icon, then a click on top of one of your walls or towers: GCT 69 with the spot's
        height, which the UI takes from TileMapState 0x4FFBA0 (negative: not a spot the UI accepts)."""
        self._check(type(x) is int and type(y) is int, "x and y must be integers")
        t = Terrain(self.pid)
        i = t.tile(x, y)
        self._check(i is not None, f"({x},{y}) is off the map")
        if name == "brazier":  # its own check (0x4457EC): BRAZIER_SPOT > 0 on your wall or tower top, height from BRAZIER_HEIGHT
            ok = game_call(BRAZIER_SPOT, TMS, i, player, pid=self.pid) > 0
            height = game_call(BRAZIER_HEIGHT, TMS, i, pid=self.pid) if ok else -1
        else:
            height = game_call(TOP_HEIGHT, TMS, i, player, pid=self.pid)
        with open(f"/proc/{self.pid}/mem", "rb") as mem:
            mem.seek(TMS + 0x301C80 + 2 * i)
            blocked = struct.unpack("<h", mem.read(2))[0] & 0x1000
        self._check(height >= 0 and not blocked, f"cannot put {name} at ({x},{y}): it goes on top of one of your walls or towers")
        p5 = i32(self.pid, DECO_VARIANT) if name == "heads" else 0 if name == "brazier" else 1
        tup = (DECORATE, player, x * 8, y * 8, height, self.decorations[name], p5)
        if not queue:
            return tup
        self._queue_command(*tup, pid=self.pid, player=player)
        return {"queued": name, "x": x, "y": y, "note": "put up when game time next moves"}

    def _own_building(self, building_id, kinds=None, what="building", player=1):
        self._check(type(building_id) is int, "building_id must be an integer")
        b = next((b for b in self._check_buildings() if b["id"] == building_id and b["owner"] == player), None)
        self._check(b is not None, f"no building of yours has id {building_id}; see state()['buildings']")
        self._check(kinds is None or b["type"] in kinds, f"building {building_id} is a {b['type']}, not a {what}")
        return b

    def repair(self, building_id, player=1):
        """The repair button of one of your damaged buildings (0x466160): the game's own price for the damage
        (0x410320, wood and stone), refused while an enemy is near it (0x4A15B0: 15 tiles in a match against computer
        lords, 30 otherwise) or when you lack the wood or stone. GCT 68 (id, wood, stone, uid)."""
        self._check_budget()
        b = self._own_building(building_id, player=player)
        self._check(b["type"] in REPAIRABLE, f"a {b['type']} has no repair button; towers and gatehouses do")
        damaged = game_call(REPAIR_COST, 0x00F98520, building_id, pid=self.pid) != 0
        self._check(damaged and b["hp"] < b["max_hp"], f"{b['type']} {building_id} is not damaged")
        with open(f"/proc/{self.pid}/mem", "rb") as mem:
            mem.seek(BUILDINGS_BASE + building_id * BUILDING_SIZE + 0xEE)
            bx, by = struct.unpack("<hh", mem.read(4))
        radius = 30 if i32(self.pid, AI_MATCH) == 0 else 15
        self._check(game_call(ENEMY_NEAR, 0x012BB8C8, player, bx, by, radius, pid=self.pid) == 0,
                    f"cannot repair while the enemy is near (within {radius} tiles)")
        wood, stone = i32(self.pid, REPAIR_WOOD), i32(self.pid, REPAIR_STONE)
        stock = self._available_stock(player)
        self._check(stock["wood"] >= wood, f"repairing needs {wood} wood; you have {stock['wood']}")
        self._check(stock["stone"] >= stone, f"repairing needs {stone} stone; you have {stock['stone']}")
        self._queue_command(REPAIR, building_id, wood, stone, b["uid"], pid=self.pid, player=player)
        self._reserve_stock(player, wood=wood, stone=stone)
        return {"queued": "repair", "building_id": building_id, "wood": wood, "stone": stone,
                "note": "repaired to full hp when game time next moves"}

    def set_building_active(self, building_id, active, player=1):
        """The sleep button of one of your buildings (0x4660B0): GCT 43 with its BuildingType. The game puts EVERY building
        of yours of that type to sleep, or wakes them all (a flag per type, 0x4660F0); sleeping buildings stop working."""
        self._check_budget()
        b = self._own_building(building_id, player=player)
        self._check(type(active) is bool, "active must be true or false")
        bt = BT_OF.get(b["type"], 0) if b["type"] != "keep" else 99
        self._check(bt in SLEEPABLE, f"a {b['type']} cannot be put to sleep (its panel has no sleep button)")
        with open(f"/proc/{self.pid}/mem", "rb") as mem:
            mem.seek(ASLEEP + STRIDE * (player - 1) + bt)
            asleep = mem.read(1)[0] != 0
        key = ("asleep", player, bt)
        if getattr(self, "_mvm_paused", False):
            asleep = self._toggle_overlay.get(key, asleep)
        if asleep == active:  # the button toggles; only press it when the state differs
            self._queue_command(SLEEP, bt, pid=self.pid, player=player)
            if getattr(self, "_mvm_paused", False):
                self._toggle_overlay[key] = not asleep
        return {"queued": "set_building_active", "type": b["type"], "active": active,
                "note": f"every {b['type']} of yours {'works' if active else 'sleeps'} from when game time next moves"}

    def set_workshop_product(self, building_id, weapon, player=1):
        """A workshop panel's weapon button (0x465200): GCT 33 (id, weapon good, uid); then the UI notes the choice in your
        player record (+0x10). Only the two weapons of that workshop, and only those this map's panel offers."""
        self._check_budget()
        b = self._own_building(building_id, {"fletcher", "poleturner", "blacksmith"}, "fletcher, poleturner or blacksmith", player=player)
        pair = WORKSHOP_PRODUCTS[BT_OF[b["type"]]]
        self._check(weapon in pair, f"a {b['type']} makes {pair[0]} or {pair[1]}")
        good = GOODS[weapon]
        self._check(i32(self.pid, WEAPON_UI[good]) != 0, f"this map does not let you make {weapon}")
        self._queue_command(PRODUCT, building_id, good, b["uid"], pid=self.pid, player=player)
        self._ui_write(LAST_WEAPON + STRIDE * (player - 1), good, pid=self.pid)
        return {"queued": "set_workshop_product", "building_id": building_id, "weapon": weapon,
                "note": "it makes this from its next piece of work"}

    def set_food_allowed(self, food, allowed, player=1):
        """A granary panel's food toggle (0x43FBB0): the UI flips your "do not eat" flag for that food itself, with no
        command; the bridge makes the same write inside a frame."""
        self._check_budget()
        self._check(food in FOOD_SLOT, f"food must be one of {sorted(FOOD_SLOT)}")
        self._check(type(allowed) is bool, "allowed must be true or false")
        self._check(i32(self.pid, AI_MATCH) in (0, 99), "the granary's food toggles are not available here")
        self._check(any(b["owner"] == player and b["type"] == "granary" for b in self._check_buildings(base=True)),
                    "you need a granary: its panel has the food toggles")
        addr = FOOD_BANNED + STRIDE * (player - 1) + 2 * FOOD_SLOT[food]
        with open(f"/proc/{self.pid}/mem", "rb") as mem:
            mem.seek(addr)
            banned = struct.unpack("<h", mem.read(2))[0] != 0
        key = ("food", player, food)
        if getattr(self, "_mvm_paused", False):
            banned = self._toggle_overlay.get(key, banned)
        if banned == allowed:
            self._ui_write(addr, 0 if allowed else 1, size=2, pid=self.pid)
            if getattr(self, "_mvm_paused", False):
                self._toggle_overlay[key] = not banned
        return {"food": food, "allowed": allowed}

    # G5 (sdk_level >= 5; docs/re-findings-defences.md): castle defences
    def set_gate(self, building_id, open, player=1):
        """A gatehouse's or drawbridge's panel button (0x465480): GCT 45 (id, state, uid), then the UI notes the state in
        your player record. Open lets units through; closed (raised, for a drawbridge) stops everyone, yours too."""
        self._check_budget()
        b = self._own_building(building_id, GATES, "gatehouse or drawbridge", player=player)
        self._check(type(open) is bool, "open must be true or false")
        state = GATE_OPEN if open else GATE_CLOSED
        self._queue_command(SET_GATE, building_id, state, b["uid"], pid=self.pid, player=player)
        self._ui_write(LAST_GATE + STRIDE * (player - 1), state, pid=self.pid)
        return {"queued": "set_gate", "building_id": building_id, "open": open, "note": "when game time next moves"}

    # G6 (sdk_level >= 6; docs/re-findings-allies.md): the Allies panel. Every button is GCT 113 (kind, ...), executed by
    # 0x486140; the checks below are the ones the panel's own handlers (0x4B1410, 0x4B14C0) make before queuing.
    def _ally(self, ally):
        self._check(ally in self.allies, f"player {ally} is not your ally; allies: {sorted(self.allies)}")
        self._check(any(l["owner"] == ally and l["alive"] for l in self._lords(self.ally_lords, self._check_units())),
                    f"your ally (player {ally}) has no lord left")

    def _goods_amount(self, good, qty):
        self._check(good in GOODS, f"unknown good {good!r}; one of {sorted(GOODS)}")
        # the panel's amount buttons add 5, 10, 25, 100 or 500: every multiple of 5 and nothing else
        self._check(type(qty) is int and qty > 0 and qty % 5 == 0, "qty must be a positive multiple of 5")
        return GOODS[good]

    def ally_order(self, ally, order, target=None):
        """Set Orders (0x4B1410): attack an enemy lord (his portrait), defend my castle (11) or cancel orders (10). The ally
        answers when time next moves (0x4AD2F0: an AI agrees only when its army is strong enough); state()["allies"]
        shows his order if he agreed."""
        self._check_budget()
        self._ally(ally)
        self._check(order in ("attack", "defend", "cancel"), "order must be 'attack', 'defend' or 'cancel'")
        if order == "attack":
            alive = [l["owner"] for l in self._lords(self.enemy_lords, self._check_units()) if l["alive"]]
            self._check(target in alive, f"target must be an enemy player with a lord; one of {sorted(alive)}")
            button, target = sorted(alive).index(target) + 1, target  # the Set Orders portraits, one per enemy lord
        else:
            self._check(target is None, "only an attack order takes a target")
            button, target = (11 if order == "defend" else 10), 0
        self._queue_command(ALLY_REQUEST, ALLY_ORDER, target, ally, 1, button, pid=self.pid)
        return {"queued": "ally_order", "ally": ally, "order": order, **({"target": target} if order == "attack" else {}),
                "note": "your ally answers when game time next moves; state()['allies'] shows his order if he agreed"}

    def _room(self, player, gid):
        return game_call(STORE_ROOM, STORE_ROOM_THIS, player, gid, pid=self.pid)

    def _send(self, ally, gid, qty, what):
        stock = self._available_stock()
        if gid == GOODS["gold"]:
            self._check(stock["gold"] >= qty, f"you have {stock['gold']} gold, not {qty}")
        else:
            have = stock[what]  # 0x115C2C8 + (me*0xE7D + good)*4, as the panel reads it
            self._check(have >= qty, f"you have {have} {what}, not {qty}")
            room = self._room(ally, gid)
            self._check(room >= 0, f"your ally has no store for {what}")
            self._check(room > 0, f"your ally has no room for {what}")
            qty = min(qty, room)  # the panel sends only what fits (0x4B1870)
        self._queue_command(ALLY_REQUEST, ALLY_SEND, ally, gid, qty, 1, pid=self.pid)
        self._reserve_stock(1, **{what: qty})
        return qty

    def ally_send_goods(self, ally, good, qty):
        """Send Goods (0x4B14C0, thumbs up): goods leave your stock and enter your ally's when time next moves, as much as
        his stores can take."""
        self._check_budget()
        self._ally(ally)
        gid = self._goods_amount(good, qty)
        sent = self._send(ally, gid, qty, good)
        return {"queued": "ally_send_goods", "ally": ally, "good": good, "qty": sent, "note": "when game time next moves"}

    def ally_request_goods(self, ally, good, qty):
        """Request Goods (0x4B14C0 on the request modal): your stores need room for them, then the ally decides at once
        (0x4D0520: he never gives gold, and keeps a reserve of each good); if he agrees they arrive when time next moves."""
        self._check_budget()
        self._ally(ally)
        gid = self._goods_amount(good, qty)
        if gid != GOODS["gold"]:
            room = self._room(1, gid)
            self._check(room >= 0, f"you have no store for {good}")
            self._check(room >= qty, f"you have room for {room} {good}, not {qty}")
        self._check(game_call(ALLY_WILLING, AI_PERSONALITIES, ally, gid, qty, pid=self.pid) != 0,
                    f"your ally refuses to give {qty} {good}")
        self._queue_command(ALLY_REQUEST, ALLY_ASK, ally, gid - 1, qty, 1, pid=self.pid)
        return {"queued": "ally_request_goods", "ally": ally, "good": good, "qty": qty, "note": "when game time next moves"}

    def _ally_request(self, ally):
        """The goods this ally asked us for (word pair 0x115F61C/0x115F630, slot us*0x1CFA + ally), or None."""
        at = 2 * (1 * REQ_STRIDE + ally)
        gid, qty = i32(self.pid, REQ_GOOD + at) & 0xFFFF, i32(self.pid, REQ_QTY + at) & 0xFFFF
        name = next((n for n, i in GOODS.items() if i == gid), None)
        return {"good": name, "qty": qty} if gid >= 2 and name else None

    def ally_answer(self, ally, accept):
        """Answer the ally's goods request: accept sends what he asked for (as Send Goods does), refuse tells him no
        (0x4AE010)."""
        self._check_budget()
        self._ally(ally)
        self._check(type(accept) is bool, "accept must be true or false")
        req = self._ally_request(ally)
        self._check(req is not None, f"your ally (player {ally}) has not asked you for anything")
        if accept:
            sent = self._send(ally, GOODS[req["good"]], req["qty"], req["good"])
            return {"queued": "ally_answer", "ally": ally, "accept": True, "good": req["good"], "qty": sent,
                    "note": "when game time next moves"}
        self._queue_command(ALLY_REQUEST, ALLY_REFUSE, ally, 0, 0, 1, pid=self.pid)
        return {"queued": "ally_answer", "ally": ally, "accept": False, "note": "when game time next moves"}

    def _allies_panel(self):
        """What the Allies panel shows per ally (0x4ACA98..0x4ACE50): his goods request of you and his current order."""
        out = []
        for p in sorted(self.allies):
            kind, target = i32(self.pid, ALLY_ORDER_KIND + STRIDE * p), i32(self.pid, ALLY_ORDER_TARGET + STRIDE * p)
            order = {"attack": target} if kind == 1 else "defend" if kind == 2 else None
            out.append({"player": p, "request": self._ally_request(p), "order": order})
        return out

    # G6 information panels (docs/re-findings-allies.md): each scribe page's draw function recomputes its numbers from raw
    # player state (it does not read the weekly stored factors); these mirror that arithmetic field for field.
    def _rec(self, off, p=1):
        return i32(self.pid, REC0 + STRIDE * p + off)

    def _popularity_page(self, player=1):
        r = lambda off: self._rec(off, player)
        gated = r(0x2180) != 0  # food, tax and crowding show 0 until the town has started (0x43E6C0)
        food = (-200 if r(0x20A0) == 0 else {0: -200, 1: -100, 2: 0, 3: 100, 4: 200}.get(r(0x218C), 0)) \
            + {2: 25, 3: 50, 4: 75}.get(r(0x20A8), 0)
        tax = 25 if r(0x14) < 3 and r(0x50C) <= 0 else TAX_POP[min(max(r(0x2188), 0), 11)]
        crowd = r(0x80)
        crowding = 0 if crowd <= 100 else -50 * min((crowd - 81) // 20, 5)
        blessed = r(0x240)
        religion = RELIGION_POP(blessed) + (25 if r(0x28C) else 0) + (50 if r(0x290) else 0)
        ale_pct = game_call(ALE_COVERAGE, GAME_CORE, player, pid=self.pid)
        ale = 0 if ale_pct < 25 else 50 * min(ale_pct // 25, 4)
        factors = {"food": food if gated else 0, "tax": tax if gated else 0, "crowding": crowding if gated else 0,
                   "fear_factor": 25 * r(0x2134), "religion": religion, "ale_coverage": ale}
        raw = dict(factors)
        for i, off in enumerate((0x2318, 0x231A, 0x2310, 0x2312, 0x2314, 0x2316)):  # optional event lines (shorts)
            v = struct.unpack("<h", struct.pack("<i", r(off))[:2])[0]
            if v:
                raw[f"event_{i}"] = v
        if r(0x2228):
            raw["event_flag"] = 400
        out = {k: _pop_drawn(v) for k, v in raw.items()}
        out["coming_month"] = _pop_drawn(sum(raw.values()))
        return out

    def report(self, page, player=1):
        """One scribe page, the numbers it draws (overview book, then a page button). Pages: popularity, fear, religion,
        army, food, population, stores, weapons; and 'merit' (the crown's Order of Merit)."""
        self._check(page in REPORT_PAGES, f"unknown page {page!r}; one of {list(REPORT_PAGES)}")
        r = lambda off: self._rec(off, player)
        if page == "popularity":
            return self._popularity_page(player=player)
        if page == "fear":
            lvl = r(0x2134)
            return {"good_things": r(0x212C), "bad_things": r(0x2130), "popularity_effect": lvl,
                    **({"next_level_in": r(0x2138)} if abs(lvl) < 5 else {}), "efficiency_pct": r(0x211C)}
        if page == "religion":
            b = r(0x240)
            return {"priests": r(0x2298), "blessed_pct": b, "popularity_effect": RELIGION_POP(b) // 25,
                    **({"next_level_at": 25 if b < 25 else 50 if b < 50 else 75 if b < 75 else 100} if b < 95 else {})}
        if page == "food":
            st = self._stock(player)
            return {f: st[f] for f in ("meat", "cheese", "bread", "apples")}  # 0x43FAC0: stock indexes 12, 11, 10, 13
        if page in ("stores", "weapons"):
            st = self._stock(player)
            return {k: st[k] for k in (STORE_GOODS if page == "stores" else WEAPON_GOODS)}
        if page == "army":
            mine = [u for u in self._check_units() if u["owner"] == player and u["hp"] > 0]
            counts = {}
            for u in mine:
                name = self.unit_names.get(u["type"])
                if name and name not in ("lord", "peasant") and u["type"] in ARMY_PAGE_TYPES:
                    counts[name] = counts.get(name, 0) + 1
            return {"troops": counts, "fear_bonus": 5 * r(0x2134)}
        if page == "population":  # a graph of the population, one point per month (0x43F6A0)
            n = min(i32(self.pid, POP_MONTHS), 300)
            raw = read_bytes(self.pid, POP_HISTORY + player * 0x258, 2 * n) if n else b""
            return {"history": list(struct.unpack(f"<{n}h", raw))}
        return self._merit()

    def _game_text(self, group, idx):
        """A string from the game's own text table (0x46A050, thiscall on 0x2157578), as the panels draw it."""
        ptr = game_call(GAME_TEXT, GAME_TEXT_THIS, group, idx, pid=self.pid) & 0xFFFFFFFF
        return read_bytes(self.pid, ptr, 200).split(b"\0")[0].decode("latin-1") if ptr else None

    def building_info(self, building_id, player=1):
        """What one of your buildings' panel prints (select it): its numbers and status lines, per panel
        (docs/re-findings-allies.md). Other players' buildings have no panel."""
        self._check(type(building_id) is int, "building_id must be an integer")
        b = next((b for b in self._check_buildings() if b["id"] == building_id), None)
        self._check(b is not None and b["owner"] == player, f"building {building_id} is not one of yours")
        kind, r = b["type"], lambda off: self._rec(off, player)
        out = {"id": building_id, "type": kind}
        if kind == "hovel":  # 0x43BD60: a fixed text
            out["houses"] = 8
        elif kind == "granary":  # 0x43B3B0: the town's food, not this granary's
            months = r(0x2190)
            out.update(food_units=r(0x209C), months_supply=None if months < 0 else months, food_types_eaten=r(0x20A8),
                       rations=RATION_NAMES[r(0x18)] if 0 <= r(0x18) <= 4 else r(0x18),
                       # G7 (G6 verifier note): the panel's two popularity faces, the food factor's parts as the scribe's
                       # popularity page computes them (_popularity_page), in the panel's units (1 = 25)
                       rations_popularity=(-200 if r(0x20A0) == 0 else {0: -200, 1: -100, 2: 0, 3: 100, 4: 200}.get(r(0x218C), 0)) // 25,
                       variety_popularity={2: 25, 3: 50, 4: 75}.get(r(0x20A8), 0) // 25)
        elif kind == "keep":  # 0x43A9F0
            out.update(peasants=r(0x2180), tax=r(0x14) - 3)
        elif kind in HP_BAR_PANELS:  # 0x43E350: "cur/max", gatehouses and towers only
            out.update(hp=b["hp"], max_hp=b["max_hp"])
        worker = self._worker_line(building_id)
        if worker:
            out["worker"] = worker
        if kind in ("fletcher", "blacksmith", "poleturner"):  # 0x439440: two status lines by state shorts
            # ponytail: the product-icon branch (a type-8 worker the game says is busy) is not mirrored
            base = BUILDINGS_BASE - 0x14 + building_id * BUILDING_SIZE  # the record proper starts 0x14 earlier
            for label, off, table in ((3, 0x2A2, WORKSHOP_LINE1), (4, 0x2A4, WORKSHOP_LINE2)):
                st = struct.unpack("<h", read_bytes(self.pid, base + off, 2))[0]
                if st in table:
                    out.setdefault("status", []).append(f"{self._game_text(0x21, label)} {self._game_text(0x21, table[st])}")
        return out

    def _worker_line(self, building_id):
        """The panel's "Worker:" line (widget 0x4476B0, drawn under every building panel), branch for branch; the
        activity comes from the game's own classifier of the worker (0x537F60 -> text group 0x56). Branches the widget
        dispatches elsewhere (its cases 0..3) are not mirrored and return None."""
        base = BUILDINGS_BASE - 0x14 + building_id * BUILDING_SIZE
        h = lambda off: struct.unpack("<h", read_bytes(self.pid, base + off, 2))[0]
        # Widget 0x4476B0 also suppresses panel 70; this call does not select the building, so the
        # current UI panel cannot identify the requested building's panel. Panel-70 mapping is unverified.
        if h(0x1AE) == 0 and h(0x1B0) == 0:
            return None
        bt = h(0xE6)
        if 0x24 <= bt <= 0x26 or 0x28 <= bt <= 0x2C or h(0x1AC) <= 0:
            return None
        text = lambda grp, i: self._game_text(grp, i)
        if h(0x2D0) == 0:
            return text(0x12, 9)
        if read_bytes(self.pid, base + 0x2C7, 1)[0]:
            return text(0x12, 7)
        if h(0x1B0):
            return text(0x12, 3 if h(0x1AE) == 0 else 4 + h(0x1B0))
        n = h(0x1AE)
        workers = [h(0x1B2 + 2 * i) for i in range(max(n, 0))]
        if n > 0 and any(struct.unpack("<h", read_bytes(self.pid, UNITS + u * UNIT_SIZE + 0x8E, 2))[0] == 1 for u in workers):
            return text(0x12, 4)
        case = read_bytes(self.pid, WORKER_CASES + bt - 5, 1)[0] if 0 <= bt - 5 <= 0x1D else 4
        if case != 4 or not workers:
            return None
        ui_write(WORKER_GOOD_SLOT, 0, pid=self.pid)
        code = game_call(WORKER_CLASSIFY, UNITS_STATE, workers[-1], WORKER_GOOD_SLOT, pid=self.pid)
        if code <= 0:
            return text(0x12, 0xA)
        good = i32(self.pid, WORKER_GOOD_SLOT)
        if code in (10, 6, 9) and good > 0:
            act = f"{text(0x56, {10: 0x65, 6: 0x64, 9: 0x67}[code])} {text(2, good)}" + (f" {text(0x56, 0x66)}" if code == 10 else "")
        else:
            act = text(0x56, code)
        return f"{text(0x12, 0xA)} {act}"

    def _merit(self):
        """The Order of Merit (0x4AE0F0): per lord still in the game, his treasury (never below 0) and troops."""
        rows = []
        for p in range(1, 9):
            if not read_bytes(self.pid, MERIT_ACTIVE + p, 1)[0]:
                continue
            rows.append({"player": p, "gold": max(0, self._rec(0x50C, p)), "troops": self._rec(0x53C, p)})
        return {"lords": rows}

    def _line(self, x1, y1, x2, y2, most=100):
        self._check(all(type(v) is int for v in (x1, y1, x2, y2)), "x1, y1, x2, y2 must be integers")
        self._check(x1 == x2 or y1 == y2, "a line runs straight: x1 == x2 or y1 == y2")
        n = max(abs(x2 - x1), abs(y2 - y1)) + 1
        self._check(n <= most, f"a line is at most {most} tiles")
        dx, dy = (x2 > x1) - (x2 < x1), (y2 > y1) - (y2 < y1)
        t = Terrain(self.pid)
        line = [(x1 + k * dx, y1 + k * dy) for k in range(n)]
        for x, y in line:
            self._check(t.tile(x, y) is not None, f"({x},{y}) is off the map")
        return line

    def dig_moat(self, unit_ids, x, y, player=1):
        """Diggers selected, then a click on a tile of your moat plan: GCT 36 instruction 6 (x, y, 1000). They dig the
        plan out tile by tile; a dug tile is moat, which ground units cannot cross."""
        self._check_budget()
        live = self._own_army(unit_ids, player)
        self._check(all(live[i]["type"] in DIGGERS for i in unit_ids),
                    f"only {DIGGER_NAMES} dig moats")
        self._check(type(x) is int and type(y) is int, "x and y must be integers")
        t = Terrain(self.pid)
        i = t.tile(x, y)
        self._check(i is not None and t.logic[i] & L_MOAT_PLAN, f"({x},{y}) is not a tile of your moat plan; plan_moat first")
        self._order(unit_ids, I_DIG_MOAT, x, y, DIG_P4, player=player)
        self._drop_orders(unit_ids)
        return {"queued": "dig_moat", "units": len(unit_ids), "x": x, "y": y}

    def _mount(self, name, x, y, player=1):
        """The military page's mangonel or ballista icon, then a click on one of your square or round towers: the UI checks
        the price with the game's own 0x457B80 and queues GCT 42 at the tower's mount spot (its corner + 2)."""
        self._check(type(x) is int and type(y) is int, "x and y must be integers")
        t = Terrain(self.pid)
        i = t.tile(x, y)
        self._check(i is not None, f"({x},{y}) is off the map")
        bid = t.building[i]
        b = next((b for b in self._check_buildings(base=True) if b["id"] == bid), None) if bid > 0 else None
        with open(f"/proc/{self.pid}/mem", "rb") as mem:
            mem.seek(BUILDINGS_BASE + bid * BUILDING_SIZE + B_TYPE)
            bt = struct.unpack("<h", mem.read(2))[0] if bid > 0 else 0
            mem.seek(BUILDINGS_BASE + bid * BUILDING_SIZE + TOWER_ENGINE)
            has_engine = mem.read(1)[0] if bid > 0 else 0
        self._check(b is not None and b["owner"] == player and bt in MOUNT_TOWERS and t.logic[i] & L_TOWER_TOP,
                    f"a {name} goes on top of one of your square or round towers; ({x},{y}) is not one")
        self._check(not has_engine, f"tower {bid} already carries an engine")
        self._check(t.unit[i] == 0, f"a unit stands on ({x},{y}); click a free spot on the tower top")
        mapper, unit = MOUNTS[name]
        self._check(game_call(CAN_PAY, 0x0112B0B8, mapper, player, 0, pid=self.pid) != 0, f"you cannot pay for a {name}")
        mx, my = b["x"] + 2, b["y"] + 2
        self._queue_command(MOUNT, mx * 8 + 4, my * 8 + 4, t.height[t.tile(mx, my)], unit, pid=self.pid, player=player)
        return {"queued": name, "tower_id": bid, "note": "put up when game time next moves; engineers man it (man())"}

    def oil_duty(self, engineer_ids, smelter_id, player=1):
        """Engineers selected, then a click on your oil smelter: instruction 15 (id, uid). They work it and carry its oil
        pots to where you send them."""
        self._check_budget()
        live = self._own_army(engineer_ids, player)
        self._check(all(live[i]["type"] == UNIT_TYPE["engineer"] for i in engineer_ids), "only engineers work an oil smelter")
        b = self._own_building(smelter_id, {"oil_smelter"}, "oil smelter", player=player)
        self._order(engineer_ids, I_OIL_DUTY, smelter_id, b["uid"], player=player)
        self._drop_orders(engineer_ids)
        return {"queued": "oil_duty", "units": len(engineer_ids), "smelter_id": smelter_id}


    def _carries_oil(self, unit_id):
        # G5b: unit +0x388 (short) is the engineer's oil pot; the smelter's worker fills it for an engineer waiting on oil
        # duty (state 9) at the end of its pour animation (0x4161F0), one pot per oil, and the pour clears it (0x565BE7).
        # The pour cursor (0x535680) and the order (0x52892F) also need +0x2A0 == 0 (+0x388 is a union field: the smelter's
        # worker carrying pitch reads 1 there too)
        return self._unit_short(unit_id, U_OIL_POT) != 0 and self._unit_short(unit_id, U_JOB) == 0

    def _fire_spots(self):
        """The game's pitch-ditch list: {index: (owner, x, y, serial)}."""
        n = min(i32(self.pid, PITCH_COUNT), 4000)
        with open(f"/proc/{self.pid}/mem", "rb") as mem:
            mem.seek(FIRE_SPOTS)
            blob = mem.read(FIRE_SPOT_SIZE * n)
        out = {}
        for k in range(1, n):
            v, owner, x, y = struct.unpack_from("<ihhh", blob, k * FIRE_SPOT_SIZE)
            if owner:
                out[k] = (owner, x, y, v)
        return out

    def _team(self, player):
        return i32(self.pid, TEAM + 4 * player)

    def light_pitch(self, unit_ids, x, y, player=1):
        """Archers selected, their lead (the first id) beside a lit brazier, then a click on a pitch-ditch tile of yours
        within the UI's reach: instruction 34. They shoot burning arrows into the ditch, which burns."""
        self._check_budget()
        live = self._own_army(unit_ids, player)
        self._check(all(live[i]["type"] in LIGHTERS for i in unit_ids), "only archers and Arabian archers light pitch")
        self._check(type(x) is int and type(y) is int, "x and y must be integers")
        spot = next(((k, v) for k, (owner, bx, by, v) in self._fire_spots().items()
                     if (bx, by) == (x, y) and self._team(owner) == self._team(player)), None)
        self._check(spot is not None, f"there is no pitch ditch of yours at ({x},{y})")
        lead = live[unit_ids[0]]
        h = self._unit_short(unit_ids[0], U_HEIGHT_A) + self._unit_short(unit_ids[0], U_HEIGHT_B)
        self._check(game_call(BRAZIER_NEAR, ENTITIES, lead["x"], lead["y"], h, pid=self.pid) != 0,
                    "no brazier of yours is lit beside your archers (their first unit must stand within 3 tiles of one)")
        reach2 = i32(self.pid, LIGHT_RANGE2)
        self._check((lead["x"] - x) ** 2 + (lead["y"] - y) ** 2 <= reach2,
                    f"the pitch at ({x},{y}) is too far from your archers")
        self._order(unit_ids, I_LIGHT, *spot, player=player)
        self._drop_orders(unit_ids)
        return {"queued": "light_pitch", "units": len(unit_ids), "x": x, "y": y}

    def delete_wall(self, x, y, player=1):
        """The Delete tool on one of your wall tiles: GCT 41 (tile index, 50) (refund percent, halved by the game for
        a low wall; executor 0x4826C0). The tool does nothing on moat plans or pitch (un-plan with plan_moat(dig=False))."""
        self._check_budget()
        self._check(type(x) is int and type(y) is int, "x and y must be integers")
        t = Terrain(self.pid)
        i = t.tile(x, y)
        self._check(i is not None and t.logic[i] & L_WALL and self._wall_owner(i) == player, f"({x},{y}) is not one of your wall tiles")
        self._queue_command(DELETE_WALL, i, DEMOLISH_REFUND, pid=self.pid, player=player)
        return {"queued": "delete_wall", "x": x, "y": y, "note": "removed when game time next moves; half its stone is refunded"}

    def fill_moat(self, unit_ids, x, y, player=1):
        """Diggers selected, then a click on a moat tile the UI offers to fill (an enemy's): instruction 7 (x, y, 1000).
        They carry earth into it until it is land again."""
        self._check_budget()
        live = self._own_army(unit_ids, player)
        self._check(all(live[i]["type"] in DIGGERS for i in unit_ids),
                    f"only {DIGGER_NAMES} fill moats")
        self._check(type(x) is int and type(y) is int, "x and y must be integers")
        t = Terrain(self.pid)
        i = t.tile(x, y)
        # G5b: the moat list keeps our own dug tiles too (so FILLABLE answers there); units fill only another team's dug
        # entries (0x5111D0 mode 2), and the UI showed no fill cursor over our own
        e = self._moat_entry(i) if i is not None and t.logic[i] & L_MOAT else None
        self._check(e is not None and e[1] == 2 and self._team(e[0]) != self._team(player),
                    f"({x},{y}) is not a moat you can fill (only an enemy's dug moat)")
        self._order(unit_ids, I_FILL_MOAT, x, y, DIG_P4, player=player)
        self._drop_orders(unit_ids)
        return {"queued": "fill_moat", "units": len(unit_ids), "x": x, "y": y}

    def _moat_entry(self, tile):
        """(owner, kind) of the moat list's active entry for this tile, or None."""
        n = min(i32(self.pid, MOAT_COUNT), 16000)
        with open(f"/proc/{self.pid}/mem", "rb") as mem:
            mem.seek(MOAT_LIST)
            blob = mem.read(MOAT_REC * n)
        for k in range(n):
            t, = struct.unpack_from("<i", blob, k * MOAT_REC)
            if t == tile and blob[k * MOAT_REC + 0xC]:
                return blob[k * MOAT_REC + 0xC], blob[k * MOAT_REC + 0xE]
        return None

    def plan_moat(self, x1, y1, x2, y2, dig=True, player=1):
        """The gates page's moat button and a drag from (x1, y1) to (x2, y2): the game marks the moat plan on the tiles
        it accepts (land without buildings or walls), a 2-tile brush every other tile. dig=False is the "don't dig" button
        over a plan. Diggers then dig it (dig_moat). The plan costs nothing."""
        self._check_budget()
        self._check(type(dig) is bool, "dig must be true or false")
        line = self._line(x1, y1, x2, y2)
        for x, y in line[::2] + ([line[-1]] if len(line) % 2 == 0 else []):  # the drag's first and last tile, every other between
            self._queue_command(BRUSH, x, y, MOAT_BRUSH, MOAT_BIT, 0 if dig else UNPLAN_FLAG, pid=self.pid, player=player)
        return {"queued": "plan_moat" if dig else "unplan_moat", "tiles": len(line), "note": "marked when game time next moves"}

    def set_rations(self, level, player=1):
        self._check_budget()
        self._check(level in RATION_NAMES, f"rations must be one of {RATION_NAMES}")
        self._effect(set_rations, RATION_NAMES.index(level), self.pid, player=player)
        return {"rations": level}

    def find_sites(self, building, limit=5, near=None, player=1, region=None, diagnostics=None, probe_limit="legacy"):
        self._check(building in self.building_names or building == "keep" or (self.level >= 3 and building in SIEGE_ENGINES)
                    or (self.level >= 5 and (building in MOUNTS or building == "brazier")),
                    f"unknown building {building!r}")
        self._check(type(limit) is int and 1 <= limit <= 50, "limit must be 1..50")
        if building in MOUNTS or building == "brazier":
            t = self._check_terrain()
            own = {b["id"]: b for b in self._check_buildings(base=True) if b["owner"] == player}
            cx, cy = near or self._home(player)
            candidates = []
            for y in range(400):
                lo, hi = region.get(y, (400, -1)) if region is not None else (0, 399)
                for x in range(lo, hi + 1):
                    i = t.tile(x, y)
                    if i is None:
                        continue
                    if building in MOUNTS:
                        b = own.get(t.building[i])
                        if not b or b["type"] not in ("square_tower", "round_tower") or not t.logic[i] & L_TOWER_TOP or t.unit[i]:
                            continue
                        with open(f"/proc/{self.pid}/mem", "rb") as mem:
                            mem.seek(BUILDINGS_BASE + b["id"] * BUILDING_SIZE + TOWER_ENGINE)
                            if mem.read(1)[0]:
                                continue
                    else:
                        if not t.logic[i] & (L_WALL | L_TOWER_TOP):
                            continue
                        if game_call(BRAZIER_SPOT, TMS, i, player, pid=self.pid) <= 0:
                            continue
                        with open(f"/proc/{self.pid}/mem", "rb") as mem:
                            mem.seek(TMS + 0x301C80 + 2 * i)
                            if struct.unpack("<h", mem.read(2))[0] & 0x1000:
                                continue
                    candidates.append(((x - cx) ** 2 + (y - cy) ** 2, x, y))
            candidates.sort()
            return [{"x": x, "y": y} for _, x, y in candidates[:limit]]
        self._check(not self.menu or game_refuses(building, 200, 200, self.pid, menu=True, player=player) != HIDDEN,
                    f"cannot build {building}: this mission's build menu does not offer it")
        def accept(x, y):
            reason = game_refuses(building, x, y, self.pid, menu=self.menu, player=player)
            if diagnostics is not None and reason is not None:
                reasons = diagnostics.setdefault("game_refusals", {})
                key = str(reason)
                reasons[key] = reasons.get(key, 0) + 1
            return reason is None

        if diagnostics is not None:
            diagnostics["game_refusals"] = {}
        terrain = self._check_terrain()
        center = near or self._home(player)
        taken = self._taken(building, player) if getattr(self, "_mvm_paused", False) else self._taken()
        # ponytail: timing hook only; the source's paused footprint reuse (_fixed_snapshot) and site masks are not ported.
        options = {}  # Private detailed timings only; empty unless ServerTimings(include_probes=True).
        if type(terrain) is Terrain and (enumerated := rpc_timing.measure_enumeration()) is not None:
            options["_on_candidates"] = enumerated
        return terrain.find_sites(building, limit, center, taken, rpc_timing.measure_probes(accept),
                                  region=region, diagnostics=diagnostics, probe_limit=probe_limit, **options)

    def _home(self, player=1):
        """find_sites' default centre: your keep in missions (their maps put it anywhere), else the econ maps' (235,230)."""
        if self.mission or player != 1:
            keep = next((b for b in self._check_buildings() if b["owner"] == player and b["type"] == "keep"), None)
            if keep:
                return keep["x"], keep["y"]
        return 235, 230

    def _claims(self, new_only=False):
        """(item, seat, tiles) for every build and wall line queued in this pause, builds first. new_only: leave out the
        tiles of a crenel line that are already wall; build_wall lays nothing there, and both seats may name them."""
        for item in self._pending:
            b, x, y, player = item
            rule = QUEUED_BUILDING_RULES.get(b, {}) if getattr(self, "_mvm_paused", False) else {}
            n = rule.get("occupied", footprint(b)[1])
            yield item, player, [(x + dx, y + dy) for dy in range(n) for dx in range(n)]
        t = self._check_terrain() if new_only and any(kind == "crenel" for kind, _, _ in self._pending_walls) else None
        for item in self._pending_walls:
            tiles = list(item[1])
            if t is not None and item[0] == "crenel":
                tiles = [(x, y) for x, y in tiles if (i := t.tile(x, y)) is None or not t.logic[i] & L_WALL]
            yield item, item[2], tiles

    def _seat_opening(self, player):
        """A copy of everything one seat's queued orders change in a pause (reserved stock, wall carry, toggles), taken
        before its first order of a slice; _rewind_seat goes back to it. No order changes another seat's copy."""
        return copy.deepcopy((self._reserved.get(player), getattr(self, "_wall_sim", {}).get(player),
                              {k: v for k, v in getattr(self, "_toggle_overlay", {}).items() if k[1] == player}))

    def _rewind_seat(self, player, opening, orders):
        """Undo every order `player` queued in this pause: its effects, placements, demolitions, trades and the state
        in `opening` (_seat_opening). orders: {id(pending item): (seat, queue index)} for the queued items."""
        reserved, wall_sim, toggles = copy.deepcopy(opening)
        self._reserved.pop(player, None)
        if reserved is not None:
            self._reserved[player] = reserved
        sims = dict(getattr(self, "_wall_sim", {}))
        sims.pop(player, None)
        self._wall_sim = {**sims, **({player: wall_sim} if wall_sim is not None else {})}
        overlay = getattr(self, "_toggle_overlay", None)
        if overlay is not None:
            for key in [k for k in overlay if k[1] == player]:
                del overlay[key]
            overlay.update(toggles)
        for name in ("_pending", "_pending_walls", "_pending_demolish"):
            items = getattr(self, name, None)
            if items is not None:
                items[:] = [item for item in items if orders.get(id(item), (None,))[0] != player]
        if getattr(self, "_mvm_trade_pending", None):
            self._mvm_trade_pending[:] = [entry for entry in self._mvm_trade_pending if entry["player"] != player]
        self.effect_buffer.discard(lambda tag: tag is not None and tag[0] == player)

    def _taken(self, candidate=None, player=None):
        """Tiles blocked for a candidate by builds and walls queued in this pause. When the referee resolves cross-seat
        claims at the flush (_mvm_own_claims, admission "by-slice"), a seat's placements are checked only against its
        own queued claims, so what it may queue never depends on whether the other seat's submit came first."""
        own = player if getattr(self, "_mvm_own_claims", False) else None
        return {tile: f"a queued {item[0]}" for item, seat, tiles in self._claims() if own in (None, seat) for tile in tiles}

    def trade(self, good, qty, player=1):
        """GCT_BUY_OR_SELL (38): the game buys in lots of 5 and sells 5/10/20/50 at a time depending on stock, and checks
        neither the marketplace nor the gold (re-findings §3); the bridge does."""
        self._check_budget()
        self._check(good in GOODS and good != "gold", f"unknown good {good!r}; one of {sorted(g for g in GOODS if g != 'gold')}")
        res = GOODS[good]
        self._check(i32(self.pid, TRADEABLE + 4 * (8 if res == 7 else res)) != 0, f"{good} cannot be traded")
        self._check(type(qty) is int and qty != 0 and abs(qty) <= 500,
                    "qty must be non-zero (at most 500): > 0 buys, < 0 sells")
        self._check(i32(self.pid, MARKET_ID + STRIDE * (player - 1)) > 0, "you need a market to trade")
        if getattr(self, "_mvm_paused", False) and qty > 0:
            storage = ("granary" if good in FOODS else "stockpile" if good in STORE_GOODS
                       else "armory" if good in WEAPON_GOODS else None)
            if storage:
                self._check(any(b["owner"] == player and b["type"] == storage
                                for b in self._check_buildings(base=True)),
                            f"build a {storage} first; a {storage} queued this turn counts from next turn")
        buy, sell = i32(self.pid, PRICES + 8 * res), i32(self.pid, PRICES + 8 * res + 4)
        stock = self._check_stock(player)
        have = stock[good] - self._reserved.setdefault(player, {}).get(good, 0) if qty < 0 and qty % 5 else 0
        self._check(qty % 5 == 0 or (qty < 0 and 1 <= have < 5 and -qty == have),
                    "qty must be a multiple of 5, except to sell all remaining stock below 5")
        if qty > 0:
            lots = qty // 5
            room = self._room(player, res)
            storage = ("granary" if good in FOODS else "stockpile" if good in STORE_GOODS
                       else "armory" if good in WEAPON_GOODS else good)
            reserved_room = sum(e["qty"] for e in getattr(self, "_mvm_trade_pending", ())
                                if e["player"] == player and e["direction"] == 0 and
                                ("granary" if e["good"] in FOODS else "stockpile" if e["good"] in STORE_GOODS
                                 else "armory" if e["good"] in WEAPON_GOODS else e["good"]) == storage)
            self._check(room - reserved_room >= qty, f"not enough storage room for {qty} {good}")
            gold = stock["gold"] - self._reserved.setdefault(player, {}).get("gold", 0)
            self._check(gold >= lots * buy, f"{qty} {good} cost {lots * buy} gold ({buy} per 5); you have {gold} not yet spent")
            self._reserved.setdefault(player, {})["gold"] = self._reserved.setdefault(player, {}).get("gold", 0) + lots * buy
            for _ in range(lots):
                self._queue_command(BUY_OR_SELL, 0, res, pid=self.pid, player=player)
            receipt = {"queued": "buy", "good": good, "qty": qty, "gold": -lots * buy, "note": "bought when game time next moves"}
            if getattr(self, "_mvm_paused", False):
                self._mvm_trade_pending.append({"player": player, "good": good, "qty": qty,
                                                "resource": res, "direction": 0, "lots": lots, "receipt": receipt})
            if not self.realtime:
                self._reserve_stock(player, **{good: -qty})
            return receipt
        # The game sells all of a stock below 5, else 5 below 50, 10 below 100, 20 below 200, otherwise 50 (0x458940).
        reserved = self._reserved.setdefault(player, {})
        have, left, plan = stock[good] - reserved.get(good, 0), -qty, []
        available = stock[good] if self.realtime else have
        while left > 0:
            lot = have if have < 5 else 5 if have < 50 else 10 if have < 100 else 20 if have < 200 else 50
            self._check(0 < lot <= left, f"cannot sell exactly {-qty} {good} from {available}: the game sells "
                                         "5 at a time below 50 in stock, 10 below 100, 20 below 200, else 50")
            plan.append(lot)
            have, left = have - lot, left - lot
        reserved[good] = reserved.get(good, 0) - qty
        for _ in plan:
            self._queue_command(BUY_OR_SELL, 1, res, pid=self.pid, player=player)
        receipt = {"queued": "sell", "good": good, "qty": qty, "gold": sum(plan) * sell // 5,
                   "note": "sold when game time next moves"}
        if getattr(self, "_mvm_paused", False):
            self._mvm_trade_pending.append({"player": player, "good": good, "qty": qty,
                                            "resource": res, "direction": 1, "lots": len(plan), "receipt": receipt})
        if not self.realtime:
            self._reserve_stock(player, gold=-(sum(plan) * sell // 5))
        return receipt

    def recruit(self, unit, count=1, player=1):
        """GCT_RECRUIT_UNIT (31) once per soldier. The game takes the gold and the weapons on the next tick and the
        soldier appears when the peasant has walked to the barracks (~20-40 ticks, seen live), but it does not check for a
        barracks (re-findings §4); the bridge checks everything the game checks first, so queued recruits happen."""
        self._check_budget()
        offered = list(RECRUITABLE) + list(MERCENARIES) + (list(G2_RECRUITS) if self.level >= 2 else [])
        self._check(unit in offered, f"unknown unit {unit!r}; one of {offered}")
        self._check(type(count) is int and 1 <= count <= 50, "count must be 1..50")
        self._check(not self.menu or troop_offered(unit, self.pid), f"this mission does not offer {unit}")
        if unit in MERCENARIES:
            return self._recruit_mercenary(unit, count, player)
        if unit in G2_RECRUITS:
            return self._recruit_guild(unit, count, player)
        barracks = i32(self.pid, BARRACKS_ID + STRIDE * (player - 1))
        self._check(barracks > 0, "you need a barracks to recruit")
        t = UNIT_TYPE[unit]
        gold = i32(self.pid, RECRUIT_GOLD + 4 * (t - 22))
        goods = [r for r in (i32(self.pid, RECRUIT_GOODS + 16 * (t - 22) + 4 * k) for k in range(4)) if r > 0]
        names = {v: k for k, v in GOODS.items()}
        stock, res = self._check_stock(player), self._reserved.setdefault(player, {})  # stock promised to queued commands
        have = stock["gold"] - res.get("gold", 0)
        self._check(have >= count * gold, f"{count} {unit} cost {count * gold} gold; you have {have} not yet spent")
        for r in goods:
            have = stock[names[r]] - res.get(names[r], 0)
            self._check(have >= count, f"each {unit} needs one {names[r]}; you have {have} not yet used")
        if unit == "knight" and self.level >= 2:  # the barracks greys the knight out without a horse (fail reason 4)
            horses = self._check_horses(player) - res.get("horses", 0)
            self._check(horses >= count, f"each knight needs a horse from your stables; you have {horses} not yet used")
        idle = self._check_peasants(player) - res.get("peasants", 0)
        self._check(idle >= count, f"each recruit needs an idle peasant at the campfire; you have {idle} not yet used")
        if unit == "knight" and self.level >= 2:
            res["horses"] = res.get("horses", 0) + count
        for _ in range(count):
            self._queue_command(RECRUIT, t, barracks, pid=self.pid, player=player)
        for k, v in (("gold", count * gold), ("peasants", count), *((names[r], count) for r in goods)):
            res[k] = res.get(k, 0) + v
        return {"queued": unit, "count": count, "gold": -count * gold,
                "note": "paid when game time next moves; each soldier appears at the barracks ~40 ticks later"}

    def _recruit_mercenary(self, unit, count, player=1):
        """Arabian mercenaries: the same command (31) from the mercenary post, for gold and an idle peasant only."""
        post = i32(self.pid, MERC_POST_ID + STRIDE * (player - 1))
        self._check(post > 0, "you need a mercenary post to hire mercenaries")
        gold, res = MERCENARIES[unit] * count, self._reserved.setdefault(player, {})
        have = self._check_stock(player)["gold"] - res.get("gold", 0)
        self._check(have >= gold, f"{count} {unit} cost {gold} gold; you have {have} not yet spent")
        idle = self._check_peasants(player) - res.get("peasants", 0)
        self._check(idle >= count, f"each recruit needs an idle peasant at the campfire; you have {idle} not yet used")
        for _ in range(count):
            self._queue_command(RECRUIT, UNIT_TYPE[unit], post, pid=self.pid, player=player)
        res["gold"], res["peasants"] = res.get("gold", 0) + gold, res.get("peasants", 0) + count
        return {"queued": unit, "count": count, "gold": -gold,
                "note": "paid when game time next moves; each mercenary appears at the post shortly after"}

    def _recruit_guild(self, unit, count, player=1):
        """G2: engineers and laddermen at the engineers' guild, tunnelers at the tunnelers' guild, monks at a cathedral (the
        same command 31; the engineers' guild and cathedral portraits put the selected building in p1 (asm 0x466E71), the
        tunnelers' guild's sets p0 only (0x466FB1) and the game finds the guild itself). The game recruits them with no such building (G1);
        the UI has no button without one (the guilds' and cathedral's own panels are the only queue sites, re-findings
        §4), so the bridge refuses."""
        if unit == "monk":
            home = next((b["id"] for b in self._check_buildings()
                         if b["owner"] == player and b["type"] == "cathedral"), 0)
            self._check(home > 0, "you need a cathedral to train monks")
        else:
            home = i32(self.pid, G2_HOME[unit] + STRIDE * (player - 1))
            guild = "a tunnelers' guild" if unit == "tunneler" else "an engineers' guild"
            self._check(home > 0, f"you need {guild} to recruit {unit}")
        gold, res = G2_RECRUITS[unit] * count, self._reserved.setdefault(player, {})
        have = self._check_stock(player)["gold"] - res.get("gold", 0)
        self._check(have >= gold, f"{count} {unit} cost {gold} gold; you have {have} not yet spent")
        idle = self._check_peasants(player) - res.get("peasants", 0)
        self._check(idle >= count, f"each recruit needs an idle peasant at the campfire; you have {idle} not yet used")
        for _ in range(count):
            self._queue_command(RECRUIT, UNIT_TYPE[unit], 0 if unit == "tunneler" else home, pid=self.pid, player=player)
        res["gold"], res["peasants"] = res.get("gold", 0) + gold, res.get("peasants", 0) + count
        return {"queued": unit, "count": count, "gold": -gold,
                "note": "paid when game time next moves; each recruit walks from the campfire to its building"}

    def build_wall(self, x1, y1, x2, y2, kind="wall", partial=False, player=1):
        """GCT_PLACE_WALL (25), as the castle menu's drag does: a straight horizontal or vertical line of stone wall, or of
        stairs leading off an own wall. Half a stone per tile; the game stops a line where the stone runs out, so the
        bridge asks for all of it up front. When partial=True, valid contiguous runs are queued and blocked tiles are
        skipped instead of refusing the entire line."""
        self._check_budget()
        self._check(kind in self.wall_kinds, f"kind must be one of {list(self.wall_kinds)}")
        self._check(all(type(v) is int for v in (x1, y1, x2, y2)), "x1, y1, x2, y2 must be integers")
        self._check(type(partial) is bool, "partial must be a boolean")
        self._check(x1 == x2 or y1 == y2, "a wall runs straight: x1 == x2 or y1 == y2")
        n = max(abs(x2 - x1), abs(y2 - y1)) + 1
        self._check(n <= (12 if kind == "stairs" else 100), f"a {kind} line is at most {12 if kind == 'stairs' else 100} tiles")
        dx, dy = (x2 > x1) - (x2 < x1), (y2 > y1) - (y2 < y1)
        line = [(x1 + k * dx, y1 + k * dy) for k in range(n)]
        t = self._check_terrain()
        busy = (set(self._taken(player=player)) if getattr(self, "_mvm_paused", False) else
                {p for _, tiles, _ in self._pending_walls for p in tiles})
        if partial:
            self._check(kind in ("wall", "low_wall"), "partial=True is only supported for wall and low_wall")
            segments, skipped, run = [], [], []
            for x, y in line:
                i = t.tile(x, y)
                if i is not None and (x, y) not in busy and t.free(i) and not (t.logic[i] & L_WALL):
                    run.append((x, y))
                else:
                    if run:
                        segments.append(run)
                        run = []
                    skipped.append([x, y])
            if run:
                segments.append(run)
            self._check(bool(segments), "no valid free tiles in wall line; nothing was placed")
            total_new = sum(len(seg) for seg in segments)
            stone = self._available_stock(player)["stone"]
            lines = sum(1 for *_, p in self._pending_walls if p == player)
            sim = getattr(self, "_wall_sim", {}).get(player)
            carry = i32(self.pid, HALF_STONE + STRIDE * (player - 1)) if self.realtime else self._wall_carry[player]
            if self.realtime and self.level >= 5 and sim and sim[0] == lines > 0:
                stone, carry = sim[1], sim[2]
            elif not self.realtime and sim:
                carry = sim[2]
            half = 2 * stone - (1 if carry else 0)
            self._check(half >= total_new, f"{total_new} tiles of {kind} cost {total_new / 2:g} stone; you have {half / 2:g}")
            rem_half = half
            total_stone_spent = 0
            queued_segments = []
            for seg in segments:
                sx1, sy1 = seg[0]
                sx2, sy2 = seg[-1]
                self._queue_command(PLACE_WALL, sx1, sy1, sx2, sy2, self.wall_kinds[kind], min(rem_half, 250), pid=self.pid, player=player)
                self._pending_walls.append((kind, seg, player))
                quarters = (1 if kind == "low_wall" else 2) * len(seg) + carry
                spent = quarters >> 2
                carry = quarters & 3
                stone -= spent
                rem_half -= len(seg)
                total_stone_spent += spent
                queued_segments.append([sx1, sy1, sx2, sy2])
            self._reserve_stock(player, stone=total_stone_spent)
            self._wall_sim = {**getattr(self, "_wall_sim", {}), player: (lines + len(segments), stone, carry)}
            return {"queued": kind, "tiles": total_new, "segments": queued_segments, "skipped": skipped,
                    "stone": -total_stone_spent, "note": "built when game time next moves"}
        new = n
        for x, y in line:
            i = t.tile(x, y)
            v2 = getattr(self, "view_version", 1) == 2
            self._check(i is not None, f"({x},{y}) is off the map" + ("; nothing was placed" if v2 else ""))
            if v2 and (x, y) in busy and not (kind == "crenel" and t.logic[i] & L_WALL):
                own = getattr(self, "_mvm_own_claims", False)
                queued_wall = any((x, y) in tiles for _, tiles, p in self._pending_walls if not own or p == player)
                reason = "a wall line queued this turn" if queued_wall else self._taken(player=player)[(x, y)]
                self._check(False, f"tile ({x},{y}) is taken by {reason}; nothing was placed")
            if v2 and not (kind == "crenel" and t.logic[i] & L_WALL) and (not t.free(i) or t.logic[i] & L_WALL):
                reason = t.blocker(i) or "an obstacle"
                if t.logic[i] & L_WALL:
                    reason = "your own wall" if self._wall_owner(i) == player else "a wall"
                self._check(False, f"tile ({x},{y}) is not free: {reason}; nothing was placed")
            if kind == "crenel":
                # G5b: a crenellated wall is a new wall line laid beside a wall. The UI's line check (0x5029D0, also the
                # executor's) refuses the whole line unless every tile has a wall neighbour that is not a keep's (0x4F8640,
                # message 19); tiles already walls pass the check and the executor leaves them as they are (no stone).
                if t.logic[i] & L_WALL:
                    new -= 1
                    continue
                self._check(t.free(i) and (x, y) not in busy, f"tile ({x},{y}) is not free")
                self._check(game_call(0x4F8640, TMS, i, y, pid=self.pid) != 0,
                            f"({x},{y}): {place_reason(19)} (crenellations are laid beside a wall)" + ("; nothing was placed" if v2 else ""))
                continue
            self._check(t.free(i) and not t.logic[i] & L_WALL and (x, y) not in busy, f"tile ({x},{y}) is not free")
        if kind == "stairs":
            x, y = line[0]
            near = [t.tile(x + a, y + b) for a, b in ((1, 0), (-1, 0), (0, 1), (0, -1))]
            self._check(any(i is not None and t.logic[i] & L_WALL and not t.logic[i] & L_STAIRS and self._wall_owner(i) == player
                            for i in near), f"stairs must start next to one of your walls; ({x},{y}) is not")
        # mvm-castle: the carry is the player's own (player record +0x2150), like the stock
        stone = self._available_stock(player)["stone"]
        lines = sum(1 for *_, p in self._pending_walls if p == player)
        sim = getattr(self, "_wall_sim", {}).get(player)
        carry = i32(self.pid, HALF_STONE + STRIDE * (player - 1)) if self.realtime else self._wall_carry[player]
        if self.realtime and self.level >= 5 and sim and sim[0] == lines > 0:
            stone, carry = sim[1], sim[2]
        elif not self.realtime and sim:
            carry = sim[2]
        half = 2 * stone - (1 if carry else 0)
        self._check(half >= new, f"{new} tiles of {kind} cost {new / 2:g} stone; you have {half / 2:g}")
        self._queue_command(PLACE_WALL, x1, y1, x2, y2, self.wall_kinds[kind], min(half, 250), pid=self.pid, player=player)
        self._pending_walls.append((kind, line, player))
        # The executor charges quarter stones, carrying the remainder at player +0x2150.
        quarters = (1 if kind == "low_wall" else 2) * new + carry
        self._reserve_stock(player, stone=quarters >> 2)
        self._wall_sim = {**getattr(self, "_wall_sim", {}), player: (lines + 1, stone - (quarters >> 2), quarters & 3)}
        if self.level < 5:  # frozen reply below level 5
            return {"queued": kind, "tiles": n, "stone": -n / 2, "note": "built when game time next moves"}
        return {"queued": kind, "tiles": new, "stone": -(quarters >> 2), "note": "built when game time next moves"}

    def _wall_owner(self, i):
        with open(f"/proc/{self.pid}/mem", "rb") as mem:
            mem.seek(TMS + WALL_OWNER + i)
            return (mem.read(1)[0] & 7) + 1

    def _own_army(self, unit_ids, player=1):
        self._check(isinstance(unit_ids, list) and 1 <= len(unit_ids) <= 500 and all(type(i) is int for i in unit_ids)
                    and len(set(unit_ids)) == len(unit_ids), "unit_ids must be a list of 1..500 distinct integers")
        live = {u["id"]: u for u in self._check_units()}
        for i in unit_ids:
            u = live.get(i)
            self._check(u is not None and u["owner"] == player and u["type"] in self.unit_names and (u["hp"] > 0 or not self.mission),
                        f"unit {i} is not one of your live soldiers; see state()['units'] (owner {player})")
        return live

    def _order(self, unit_ids, instruction, *params, player=1):
        """Select exactly these units into a new tribe (commands 15, 16) and give it one unit instruction with GCT 36
        (tribe, instruction, p2..p4), as the UI does (re-findings §5; OpenSHC UnitInstructionType: 4 attack unit, 9 attack
        building, 30 disband, 31 stop, ...). Callers check the units and the parameters first."""
        if len(params) > 3:
            raise RealGameError("an instruction takes at most 3 parameters")
        self._queue_command(ATTACK, self._select(unit_ids, player), instruction, *params, pid=self.pid, player=player)

    def _check_siege_orders(self, unit_ids, live, *, moving=False):
        selected = [live[i] for i in unit_ids]
        if moving:
            self._check(not all(u["type"] in (40, 41, 61) for u in selected),
                        "trebuchets, mangonels and ballistas cannot move")
        def unable(u):
            if u["type"] not in CREW_SIZE:
                return False
            crew = u.get("crew")
            if crew is None:
                crew = self._unit_short(u["id"], U_CREW)
            return crew <= 0 or (u["type"] in AMMO_ENGINES and self._unit_short(u["id"], U_AMMO) <= 0)
        self._check(not all(unable(u) for u in selected), "selected siege engines have no crew or ammunition")

    def move(self, unit_ids, x, y, waypoints=None, player=1):
        """Select exactly these soldiers into a tribe and send it to tile (x, y), as the UI does (commands 15, 16, 17).
        G2 waypoints are visited in order before the destination (x, y)."""
        self._check_budget()
        live = self._own_army(unit_ids, player)
        self._check_siege_orders(unit_ids, live, moving=True)
        self._campaign_lord(unit_ids, live, x, y, waypoints is None, player=player)
        if waypoints is not None:
            self._check(self.level >= 2, "waypoints are not available in this task")
            pts = self._markers([*self._points(waypoints, "waypoints"), (x, y)], 2)
            tribe = self._select(unit_ids, player)
            self._queue_command(MOVE, tribe, *pts[0], -1, 1, pid=self.pid, player=player)
            for n, (wx, wy) in enumerate(pts[1:], 2):
                self._queue_command(MARKER, tribe, wx, wy, n, pid=self.pid, player=player)
            self._note_order("move", {"x": pts[-1][0], "y": pts[-1][1]}, unit_ids)
            return {"queued": "move", "units": len(unit_ids), "markers": [list(p) for p in pts],
                    "note": "they walk the markers in order when game time next moves"}
        self._check(type(x) is int and type(y) is int and Terrain(self.pid).tile(x, y) is not None, f"({x},{y}) is off the map")
        self._queue_command(MOVE, self._select(unit_ids, player), x, y, 0, 1, pid=self.pid, player=player)
        self._note_order("move", {"x": x, "y": y}, unit_ids)
        return {"queued": "move", "units": len(unit_ids), "x": x, "y": y, "note": "they set off when game time next moves"}

    def _campaign_lord(self, unit_ids, live, x=None, y=None, home_ok=True, player=1):
        """G7 (plan section 4, manual 5.8): in a historical campaign (game mode 0) your lord can only be sent back to his
        keep or ordered to attack; a move to anywhere else (markers, patrols too) is refused."""
        if i32(self.pid, GAME_MODE) != 0 or not any(live[i]["type"] == UNIT_TYPE["lord"] for i in unit_ids):
            return
        keeps = [b for b in self._check_buildings() if b["owner"] == player and b["type"] == "keep"]
        home = home_ok and type(x) is int and type(y) is int and any(abs(x - k["x"]) <= 6 and abs(y - k["y"]) <= 6 for k in keeps)
        self._check(home, "in a historical campaign your lord can only go back to his keep or attack")

    # G2 unit commands (sdk_level >= 2); the server offers them only then
    def _points(self, points, what):
        self._check(isinstance(points, list) and all(isinstance(p, (list, tuple)) and len(p) == 2 for p in points),
                    f"{what} must be a list of [x, y] pairs")
        return [tuple(p) for p in points]

    def _markers(self, pts, least):
        self._check(least <= len(pts) <= MAX_MARKERS, f"between {least} and {MAX_MARKERS} markers in all (the game keeps 9)")
        t = Terrain(self.pid)
        for x, y in pts:
            self._check(type(x) is int and type(y) is int and t.tile(x, y) is not None, f"({x},{y}) is off the map")
        return pts

    def _drop_orders(self, unit_ids):
        """Missions: a new instruction replaces an earlier move or attack these soldiers had (_check_orders)."""
        self._orders = [o for o in self._orders if not set(o["last"]) & set(unit_ids)]

    def set_stance(self, unit_ids, stance, player=1):
        """The unit panel's stance buttons: command 70 (tribe, stance) for a tribe of exactly these soldiers."""
        self._check_budget()
        self._own_army(unit_ids, player)
        self._check(stance in STANCES, f"stance must be one of {list(STANCES)}")
        self._queue_command(STANCE, self._select(unit_ids, player), STANCES[stance], pid=self.pid, player=player)
        return {"queued": "stance", "units": len(unit_ids), "stance": stance}

    def stop(self, unit_ids, player=1):
        """The unit panel's stop button: instruction 31."""
        self._check_budget()
        self._own_army(unit_ids, player)
        self._order(unit_ids, I_STOP, player=player)
        self._drop_orders(unit_ids)
        return {"queued": "stop", "units": len(unit_ids), "note": "they stop when game time next moves"}

    def disband(self, unit_ids, player=1):
        """The unit panel's disband button: instruction 30. The soldiers walk back to the campfire as peasants; the gold
        and weapons they cost are not refunded. The lord cannot be disbanded."""
        self._check_budget()
        live = self._own_army(unit_ids, player)
        self._check(all(live[i]["type"] != UNIT_TYPE["lord"] for i in unit_ids), "your lord cannot be disbanded")
        self._order(unit_ids, I_DISBAND, player=player)
        self._drop_orders(unit_ids)
        return {"queued": "disband", "units": len(unit_ids), "note": "they turn back into peasants when game time next moves"}

    def patrol(self, unit_ids, points, player=1):
        """The patrol button, then a click per marker (the first a move with p3 = 1, the rest Shift+clicks, command 71):
        the soldiers walk the markers in order and back, over and over."""
        self._check_budget()
        live = self._own_army(unit_ids, player)
        self._check_siege_orders(unit_ids, live, moving=True)
        self._campaign_lord(unit_ids, live, home_ok=False, player=player)
        pts = self._markers(self._points(points, "points"), 1)
        tribe = self._select(unit_ids, player)
        self._queue_command(MOVE, tribe, pts[0][0], pts[0][1], 1, 1, pid=self.pid, player=player)
        for n, (x, y) in enumerate(pts[1:], 2):
            self._queue_command(MARKER, tribe, x, y, n, pid=self.pid, player=player)
        self._drop_orders(unit_ids)
        return {"queued": "patrol", "units": len(unit_ids), "points": [list(p) for p in pts]}

    def attack_ground(self, unit_ids, x, y, player=1):
        """The unit panel's "attack here" (ranged soldiers only): a move to (x, y) with p3 = p4 = 0, then instruction 5
        (x, y, the UI's radius); they shoot at whatever comes inside it."""
        self._check_budget()
        live = self._own_army(unit_ids, player)
        self._check_siege_orders(unit_ids, live)
        self._check(all(live[i]["type"] in RANGED or live[i]["type"] in (39, 40, 41, 61, 77) for i in unit_ids),
                    "only ranged soldiers and ranged siege engines can attack the ground")
        self._check(type(x) is int and type(y) is int and Terrain(self.pid).tile(x, y) is not None, f"({x},{y}) is off the map")
        tribe = self._select(unit_ids, player)
        if not any(live[i]["type"] in (40, 41, 61) for i in unit_ids):
            self._queue_command(MOVE, tribe, x, y, 0, 0, pid=self.pid, player=player)
        self._queue_command(ATTACK, tribe, I_ATTACK_GROUND, x, y, GROUND_RADIUS, pid=self.pid, player=player)
        self._drop_orders(unit_ids)
        return {"queued": "attack_ground", "units": len(unit_ids), "x": x, "y": y}

    def attack_wall(self, unit_ids, x, y, player=1):
        """A click on an enemy wall tile with soldiers selected: instruction 23 with the tile's index."""
        self._check_budget()
        live = self._own_army(unit_ids, player)
        self._check_siege_orders(unit_ids, live)
        self._check(not all(live[i]["type"] in (22, 23, 70, 72, 74) for i in unit_ids),
                    "ranged soldiers cannot damage stone walls; use melee or siege")
        t = Terrain(self.pid)
        i = t.tile(x, y) if type(x) is int and type(y) is int else None
        self._check(i is not None and t.logic[i] & L_WALL, f"({x},{y}) is not a wall tile")
        owner = self._wall_owner(i)
        self._check(owner not in (0, player) and owner not in self.allies, f"the wall at ({x},{y}) is not an enemy's (player {owner})")
        self._order(unit_ids, I_ATTACK_WALL, i, player=player)
        self._drop_orders(unit_ids)
        self._slice_attacks.append({"player": player, "wall": (x, y),
                                    "positions": {i: (live[i]["x"], live[i]["y"]) for i in unit_ids}})
        return {"queued": "attack_wall", "units": len(unit_ids), "x": x, "y": y}

    def attack(self, unit_ids, target_id=None, building_id=None, player=1):
        """Select these soldiers into a tribe and order it to attack an enemy unit (commands 15, 16, 36 with instruction 4)
        or an enemy building (instruction 9, as the AI and the UI do: building id and uid)."""
        self._check_budget()
        live = self._own_army(unit_ids, player)
        self._check_siege_orders(unit_ids, live)
        self._check((target_id is None) != (building_id is None), "give exactly one of target_id or building_id")
        if building_id is not None:
            b = next((b for b in self._check_buildings() if b["id"] == building_id), None) \
                if type(building_id) is int else None
            self._check(b is not None and b["owner"] not in (0, player) and b["owner"] not in self.allies,
                        f"building {building_id} is not an enemy building; see state()['enemy']['buildings']")
            self._check(b["type"] != "keep", "keeps cannot be attacked")
            self._check(not all(live[i]["type"] in (UNIT_TYPE["engineer"], UNIT_TYPE["laddermen"], 58, 60) for i in unit_ids),
                        "selected units cannot attack buildings")
            self._slice_attacks.append({"player": player, "building_id": building_id, "target_hp": b["hp"],
                                        "positions": {i: (live[i]["x"], live[i]["y"]) for i in unit_ids}})
            self._order(unit_ids, 9, building_id, b["uid"], player=player)
            self._note_order("attack", {"building_id": building_id}, unit_ids, target_hp=b["hp"])
            return {"queued": "attack", "units": len(unit_ids), "building_id": building_id,
                    "note": "they attack when game time next moves"}
        t = live.get(target_id) if type(target_id) is int else None
        self._check(t is not None and t["owner"] not in (0, player) and t["type"] in self.unit_names and (t["hp"] > 0 or not self.mission),
                    f"unit {target_id} is not a live enemy soldier; see state()['units']")
        self._check(t["owner"] not in self.allies, f"unit {target_id} belongs to your ally (player {t['owner']})")
        self._slice_attacks.append({"player": player, "target_id": target_id, "target_hp": t["hp"],
                                    "positions": {i: (live[i]["x"], live[i]["y"]) for i in unit_ids}})
        if getattr(self, "_mvm_paused", False):
            # UI hover 0x4355FD..0x43584F and click 0x43700E..0x437042 use the
            # selected-type reference at 0x536A60 and thresholds at 0x4378E0/0x4378FC.
            priority = (22, 38, 23, 70, 74, 72, 76, 77, 39, 40, 41, 61, 24, 25, 26, 27,
                        28, 5, 29, 30, 37, 71, 73, 75, 55, 58, 59, 60)
            thresholds = {22: 2916, 23: 2916, 70: 2916, 74: 2916, 77: 2916,
                          39: 5625, 40: 7225, 61: 7225, 41: 4900, 72: 484, 76: 121}
            rank = {kind: n for n, kind in enumerate(priority)}
            candidates = [live[i] for i in unit_ids if live[i]["hp"] > 0 and live[i]["type"] in rank]
            reference = min(candidates, key=lambda u: (rank[u["type"]], u["id"])) if candidates else None
            if reference is not None and reference["type"] in thresholds:
                d2 = (reference["x"] - t["x"]) ** 2 + (reference["y"] - t["y"]) ** 2
                if d2 > thresholds[reference["type"]] and not any(live[i]["type"] in (40, 41, 61) for i in unit_ids):
                    self._queue_command(MOVE, self._select(unit_ids, player), t["x"], t["y"], 0, 1,
                                        pid=self.pid, player=player)
                    self._note_order("move", {"x": t["x"], "y": t["y"]}, unit_ids)
                    return {"queued": "move", "units": len(unit_ids), "x": t["x"], "y": t["y"],
                            "converted_to_move": True, "reference_id": reference["id"],
                            "reference_type": self.unit_names[reference["type"]],
                            "distance": math.sqrt(d2), "threshold": math.isqrt(thresholds[reference["type"]]),
                            "note": "Attack became a move. Split ranged and melee or re-issue attack when closer."}
        self._order(unit_ids, 4, target_id, t["uid"], player=player)
        self._note_order("attack", {"target_id": target_id}, unit_ids, target_hp=t["hp"])
        return {"queued": "attack", "units": len(unit_ids), "target_id": target_id,
                "note": "they attack when game time next moves"}

    # G3a siege engines (sdk_level >= 3; docs/re-findings-siege.md); the server offers these only then
    def _engine(self, engine_id, player=1):
        """One of your siege engines (a unit), or a refusal."""
        u = next((u for u in self._check_units() if u["id"] == engine_id), None) if type(engine_id) is int else None
        self._check(u is not None and u["owner"] == player and u["type"] in self.engine_names,
                    f"unit {engine_id} is not one of your siege engines; see state()['units']")
        return u

    def _unit_short(self, unit_id, off):
        with open(f"/proc/{self.pid}/mem", "rb") as mem:
            mem.seek(UNITS + unit_id * UNIT_SIZE + off)
            return struct.unpack("<h", mem.read(2))[0]

    def _engine_panel(self, u, player=1):
        """What the panel of one of your catapults or trebuchets shows besides its picture: shots left."""
        if u["owner"] != player or u["type"] not in AMMO_ENGINES or self.level < 3:
            return {}
        cows = i32(self.pid, COWS + STRIDE * (player - 1))  # the Launch Cow button shows the count only while there are cows (0x438D6B)
        return {"ammo": self._unit_short(u["id"], U_AMMO), **({"cows": cows} if cows > 0 else {})}

    def _engineers(self, unit_ids, player=1):
        live = self._own_army(unit_ids, player=player)
        self._check(all(live[i]["type"] == UNIT_TYPE["engineer"] for i in unit_ids), "only engineers can do this; select engineers")

    def build_siege(self, engineer_ids, engine, x, y, player=1):
        """The mallet button with these engineers selected, an engine's icon, then a click on the map: a siege tent with
        its top-left corner at (x, y) (PLACE_BUILDING with the engineers' tribe). The game takes the engine's gold from its
        cost table when time moves; the engineers walk to the tent, build the engine and crew it."""
        self._check_budget()
        self._check(engine in SIEGE_ENGINES, f"unknown engine {engine!r}; one of {sorted(SIEGE_ENGINES)}")
        self._check(not self.menu or game_refuses(engine, 200, 200, self.pid, menu=True, player=player) != HIDDEN,
                    f"cannot build {engine}: this mission's siege menu does not offer it")  # no icon, whoever is selected
        self._engineers(engineer_ids, player=player)
        self._check(type(x) is int and type(y) is int, "x and y must be integers")
        err = self._check_terrain().site_error(engine, x, y, (self._taken(engine, player) if getattr(self, "_mvm_paused", False) else self._taken()))
        self._check(err is None, f"cannot place a {engine} tent at ({x},{y}): {err}")
        reason = game_refuses(engine, x, y, self.pid, player=player)
        self._check(reason is None, f"cannot place a {engine} tent at ({x},{y}): the game refuses it ({place_reason(reason)})")
        mapper, bt, _ = SIEGE_ENGINES[engine]
        with open(f"/proc/{self.pid}/mem", "rb") as mem:
            mem.seek(COSTS + bt * 20)
            wood, stone, _, _, gold = struct.unpack("<5i", mem.read(20))
        stock = self._available_stock(player=player)
        self._check(stock["wood"] >= wood and stock["stone"] >= stone and stock["gold"] >= gold,
                    f"a {engine} needs {gold} gold; you have {stock['gold']}")
        self._queue_command(PLACE_BUILDING, x, y, mapper, TENT_SIDE, 15, self._select(engineer_ids, player), pid=self.pid, player=player)
        self._reserve_stock(player, wood=wood, stone=stone, gold=gold)
        self._pending.append((engine, x, y, player))
        return {"queued": "build_siege", "engine": engine, "x": x, "y": y, "gold": gold,
                "note": f"the engineers walk to the tent and build it; it needs a crew of {CREW_SIZE[SIEGE_ENGINES[engine][2]]} "
                        "engineers and appears in state()['units']"}

    def man(self, engineer_ids, engine_id, player=1):
        """Engineers selected, a click on one of your engines that is short of crew (the UI's man cursor): instruction 16.
        As many of them as it needs walk to it and crew it."""
        self._check_budget()
        self._engineers(engineer_ids, player=player)
        e = self._engine(engine_id, player=player)
        need = CREW_SIZE[e["type"]] - self._unit_short(engine_id, U_CREW)
        self._check(need > 0, f"{self.engine_names[e['type']]} {engine_id} already has its full crew of {CREW_SIZE[e['type']]}")
        if self.level >= 5:  # G5b: the man cursor (0x43589A) also needs the engine reachable from a selected engineer
            self._check(self._reachable(engineer_ids[0], engine_id, player=player),
                        f"your engineers cannot reach {self.engine_names[e['type']]} {engine_id} (on a tower, they need a wall with stairs onto it)")
        self._order(engineer_ids, I_MAN, engine_id, e["uid"], player=player)
        return {"queued": "man", "engine_id": engine_id, "crew_needed": need, "note": "they walk to it when game time next moves"}

    def path_reachable(self, player, inside, outside):
        """Ask the game whether the player can walk between two sampled tiles."""
        terrain = Terrain(self.pid)
        regions = []
        with open(f"/proc/{self.pid}/mem", "rb") as mem:
            for point in (inside, outside):
                tile = terrain.tile(point["x"], point["y"])
                self._check(tile is not None, "ring sample is off the map")
                mem.seek(PATH_REGION + 2 * tile)
                region = struct.unpack("<h", mem.read(2))[0]
                self._check(region > 0, "ring sample has no walkable path region")
                regions.append(region)
        return game_call(REACHABLE, REACH_THIS, player, *regions, 1, pid=self.pid) != 0

    def _reachable(self, unit_id, target_id, player=1):
        """The game's path-region test 0x4A5320(player, region of target, region of unit, 1) as the man cursor asks it;
        a unit's region is the short at PATH_REGION[its tile (+0xD4)]."""
        def region(uid):
            with open(f"/proc/{self.pid}/mem", "rb") as mem:
                mem.seek(UNITS + uid * UNIT_SIZE + U_TILE)
                tile = struct.unpack("<i", mem.read(4))[0]
                mem.seek(PATH_REGION + 2 * tile)
                return struct.unpack("<h", mem.read(2))[0]
        return game_call(REACHABLE, REACH_THIS, player, region(target_id), region(unit_id), 1, pid=self.pid) != 0

    def unman(self, engine_id, player=1):
        """The engine selected, a click on it (the UI's exit cursor): instruction 17. Its crew steps off; an engine
        without crew takes no orders."""
        self._check_budget()
        e = self._engine(engine_id, player=player)
        self._check(self._unit_short(engine_id, U_CREW) > 0, f"{self.engine_names[e['type']]} {engine_id} has no crew")
        self._order([engine_id], I_UNMAN, engine_id, e["uid"], 0, player=player)
        return {"queued": "unman", "engine_id": engine_id}

    def buy_ammo(self, engine_id, player=1):
        """The ammo button on a catapult's or trebuchet's panel (command 86): 10 stone from the stockpile for 20 shots."""
        self._check_budget()
        e = self._engine(engine_id, player=player)
        self._check(e["type"] in AMMO_ENGINES, f"only catapults and trebuchets take ammo; {engine_id} is a {self.engine_names[e['type']]}")
        stone = self._available_stock(player)["stone"]
        self._check(stone >= AMMO_STONE, f"ammo costs {AMMO_STONE} stone; you have {stone}")
        self._queue_command(BUY_AMMO, engine_id, pid=self.pid, player=player)
        self._reserve_stock(player, stone=AMMO_STONE)
        return {"queued": "buy_ammo", "engine_id": engine_id, "stone": AMMO_STONE, "shots": AMMO_SHOTS}

    def throw_cow(self, engine_id, x, y, player=1):
        """The Launch Cow button on a catapult's or trebuchet's panel, then a click on the map: instruction 22 (x, y, 15).
        The crew throws one of your cows (from a dairy farm) at the spot; the carcass lies where it lands."""
        self._check_budget()
        e = self._engine(engine_id, player=player)
        self._check(e["type"] in AMMO_ENGINES, f"only catapults and trebuchets throw cows; {engine_id} is a {self.engine_names[e['type']]}")
        self._check(self._unit_short(engine_id, U_CREW) > 0, f"{self.engine_names[e['type']]} {engine_id} has no crew")
        self._check(i32(self.pid, COWS + STRIDE * (player - 1)) > 0, "you have no cows to throw (a dairy farm's cattle are your cows)")
        self._check(type(x) is int and type(y) is int and Terrain(self.pid).tile(x, y) is not None, f"({x},{y}) is off the map")
        self._order([engine_id], I_THROW_COW, x, y, GROUND_RADIUS, player=player)
        return {"queued": "throw_cow", "engine_id": engine_id, "x": x, "y": y, "cows": i32(self.pid, COWS + STRIDE * (player - 1))}

    def set_ladder(self, unit_ids, x, y, player=1):
        """Laddermen selected, a click on an enemy wall (the ladder cursor): instruction 24 with the wall tile's index.
        They carry a ladder to the wall and raise it; soldiers can then climb onto the wall there."""
        self._check_budget()
        live = self._own_army(unit_ids, player=player)
        self._check(all(live[i]["type"] == UNIT_TYPE["laddermen"] for i in unit_ids), "only laddermen can set a ladder; select laddermen")
        t = Terrain(self.pid)
        i = t.tile(x, y) if type(x) is int and type(y) is int else None
        self._check(i is not None and t.logic[i] & L_WALL, f"({x},{y}) is not a wall tile")
        owner = self._wall_owner(i)
        self._check(owner != player and owner not in self.allies, f"the wall at ({x},{y}) is not an enemy's (player {owner})")
        self._order(unit_ids, I_SET_LADDER, i, player=player)
        self._drop_orders(unit_ids)
        return {"queued": "set_ladder", "units": len(unit_ids), "x": x, "y": y}

    def dig_tunnel(self, unit_ids, x, y, player=1):
        """Tunnelers selected, "Dig Tunnel Here", then a click on the map: a tunnel entrance with its top-left corner at
        (x, y) (PLACE_BUILDING, mapper 66, with the tunnelers' tribe). A tunneler digs from it towards the nearest enemy
        building; when the tunnel collapses under it, that building is damaged."""
        self._check_budget()
        live = self._own_army(unit_ids, player=player)
        self._check(all(live[i]["type"] == UNIT_TYPE["tunneler"] for i in unit_ids), "only tunnelers can dig a tunnel; select tunnelers")
        self._check(type(x) is int and type(y) is int and Terrain(self.pid).tile(x, y) is not None, f"({x},{y}) is off the map")
        reason = game_refuses("tunnel", x, y, self.pid, player=player)
        self._check(reason is None, f"cannot dig a tunnel at ({x},{y}): the game refuses it ({place_reason(reason)})")
        self._queue_command(PLACE_BUILDING, x, y, *TUNNEL, 15, self._select(unit_ids, player), pid=self.pid, player=player)
        self._drop_orders(unit_ids)
        return {"queued": "dig_tunnel", "units": len(unit_ids), "x": x, "y": y}

    def advance(self, ticks):
        self._check(type(ticks) is int and 1 <= ticks <= 3000, "ticks must be 1..3000")
        if self.budget is not None:
            self._check(self.tick < self.budget, "tick budget exhausted")
            ticks = min(ticks, self.budget - self.tick)
        self._run(ticks)
        self._resolve_pending()
        return {"tick": self.tick, "ticks_left": None if self.budget is None else self.budget - self.tick, "game_over": self.game_over}

    def advance_observed(self, ticks, observe):
        """Advance one tick at a time, calling observe after each paused tick.

        A truthy observer result stops the advance. Referee pending outcomes are
        resolved after the first tick; other outcomes resolve after the interval.
        """
        self._check(type(ticks) is int and 1 <= ticks <= 3000, "ticks must be 1..3000")
        if self.budget is not None:
            self._check(self.tick < self.budget, "tick budget exhausted")
            ticks = min(ticks, self.budget - self.tick)
        start = self.tick
        end = self.tick + ticks
        while self.tick < end:
            before = self.tick
            self._run(1)
            if self.tick != before + 1:
                raise RealGameError(f"advance requested 1 tick but ran {self.tick - before}")
            if getattr(self, "_mvm_paused", False) and before == start:
                self._resolve_pending()
            if observe() or self.match_over:
                break
        self._resolve_pending()
        live = {u["id"]: u for u in units(self.pid)}
        for order in self._slice_attacks:
            if "wall" in order:
                x, y = order["wall"]
                terrain = Terrain(self.pid)
                tile = terrain.tile(x, y)
                attackers = [i for i in order["positions"] if i in live and live[i]["hp"] > 0]
                if (tile is not None and terrain.logic[tile] & L_WALL and attackers
                        and all(max(abs(live[i]["x"] - x), abs(live[i]["y"] - y)) > 1 for i in attackers)
                        and all((live[i]["x"], live[i]["y"]) == order["positions"][i] for i in attackers)):
                    self._emit("order_stalled", player=order["player"], reason="unreachable_target",
                               x=x, y=y, units=attackers)
                continue
            if "building_id" in order:
                target = next((b for b in self._check_buildings() if b["id"] == order["building_id"]), None)
                attackers = [i for i in order["positions"] if i in live and live[i]["hp"] > 0]
                if (target and target["hp"] >= order["target_hp"] and attackers
                        and all((live[i]["x"], live[i]["y"]) == order["positions"][i] for i in attackers)):
                    self._emit("order_stalled", player=order["player"], reason="unreachable_target",
                               building_id=order["building_id"], units=attackers)
                continue
            target = live.get(order["target_id"])
            attackers = [i for i in order["positions"] if i in live and live[i]["hp"] > 0]
            if (target and target["hp"] >= order["target_hp"] and attackers
                    and all((live[i]["x"], live[i]["y"]) == order["positions"][i] for i in attackers)
                    and all(not self._reachable(i, order["target_id"], player=order["player"]) for i in attackers)):
                self._emit("order_stalled", player=order["player"], reason="unreachable_target",
                           target_id=order["target_id"], units=attackers)
        self._slice_attacks.clear()
        return {"tick": self.tick, "ticks_left": None if self.budget is None else self.budget - self.tick, "game_over": self.game_over}

    # ---- real time (scenario "realtime"): once the agent first calls, the game runs at a fixed game speed (about that
    # many ticks per second) with every frame drawn; nothing pauses it except a moment at each month boundary, where the
    # month is closed exactly as in paused runs. advance(ticks) only waits for the clock. Thinking time costs game time.
    TICKS_DUE_STORE, TICKS_DUE_ORIGINAL = 0x0057C33C, bytes.fromhex("a3c07dfe01")  # mov [0x01FE7DC0], eax

    def rt_begin(self):
        """Start the clock: undo bench-bridge's one-tick-per-frame cap (the game's own speed decides ticks per frame),
        draw every frame, set the game speed."""
        with open(f"/proc/{self.pid}/mem", "r+b") as mem:
            mem.seek(self.TICKS_DUE_STORE)
            self._tick_cap = mem.read(len(self.TICKS_DUE_ORIGINAL))  # bench-bridge's cap, put back by finish()
            mem.seek(self.TICKS_DUE_STORE)
            mem.write(self.TICKS_DUE_ORIGINAL)
        write_i32(self.pid, int(re.findall(r"draw every at 0x([0-9A-F]+)", _ucp_log(self.pid))[-1], 16), 1)
        write_i32(self.pid, SPEED, self.realtime["speed"])
        self._rt_seen = ([], [], [])
        self._emit("clock_started", speed=self.realtime["speed"], wall=round(time.time(), 2))

    def rt_step(self, lock, flush):
        """Run in real time to the next month boundary (or the end of the budget): the game holds there for a moment
        while the month is closed. Lords, orders and the mission end are watched about 5 times a second meanwhile."""
        boundary = TICKS_PER_MONTH * (self._months_done + 1) if self.budget is None else min(TICKS_PER_MONTH * (self._months_done + 1), self.budget)
        first = self.tick == 0
        write_i32(self.pid, target_address(self.pid), self.start_tick + boundary)
        n = 0
        while True:
            time.sleep(0.05)
            n += 1
            if not (self.tick >= boundary and i32(self.pid, PAUSED) == 1) and n % 4 and not self.rt_stop:
                continue
            with lock:
                if first and self.tick > 0:
                    first = False
                    if i32(self.pid, seed_slot_address(self.pid)) != 0:
                        raise RealGameError("the RNG seed was not applied on the first tick")
                self._watch()
                self._rt_resolve()
                flush()
                if self.match_over or (self.tick >= boundary and i32(self.pid, PAUSED) == 1):
                    break
                if self.rt_stop:  # hold the game here; finish() takes it from this tick
                    write_i32(self.pid, target_address(self.pid), i32(self.pid, TICK))
                    wait_for(lambda: i32(self.pid, PAUSED) == 1, 30, "the clock to stop")
                    if self.tick < boundary:
                        return
        with lock:
            if self.tick == boundary:  # as in _run: a match that ends on the boundary tick still closes its month
                self._close_month()
                if self.rt_runout and not self.match_over:
                    self._rt_settle()
            flush()

    RUNOUT_MONTHS = 12  # ponytail: at most 12 months (~4 min) at real speed after the agent stops, then fast

    def _rt_settle(self):
        """Run-out after the agent stopped: keep real speed while anything changes (soldiers alive on either side,
        enemy lords' hp), so fights already under way end as they would have; stop the clock (finish() plays the
        rest fast) after two unchanged months or RUNOUT_MONTHS."""
        live = self._watch()
        mine, enemy = self._armies(live)
        hp = tuple(sorted((l["owner"], l.get("hp", 0)) for l in self._lords(self.enemy_lords, live)))
        self._rt_quiet.append((len(mine), len(enemy), hp))
        q = self._rt_quiet
        if len(q) >= self.RUNOUT_MONTHS or (len(q) >= 3 and q[-1] == q[-2] == q[-3]):
            self.rt_stop = True
            self._emit("runout_fast", months_real=len(q))
    def _rt_resolve(self):
        """Real time: report refused builds and demolitions only for orders already pending at the previous check, so
        the game has had a few frames to act on them; promised gold and peasants are free again."""
        now = (list(self._pending), list(self._pending_demolish), list(self._pending_walls))
        old = [[x for x in cur if x in seen] for cur, seen in zip(now, self._rt_seen)]
        if any(old):
            self._pending, self._pending_demolish, self._pending_walls = (list(x) for x in old)
            self._resolve_pending()
            self._pending, self._pending_demolish, self._pending_walls = (
                [x for x in cur if x not in done] for cur, done in zip(now, old))
        self.reservations = ReservationOverlay()
        self._reserved = self.reservations.resources
        self._rt_seen = (list(self._pending), list(self._pending_demolish), list(self._pending_walls))

    def rt_wait(self, ticks):
        """advance() in real time: wait until the clock has moved `ticks` (or the run is over); it does not move time."""
        self._check(type(ticks) is int and 1 <= ticks <= 3000, "ticks must be 1..3000")
        if self.budget is not None:
            self._check(self.tick < self.budget, "tick budget exhausted")
        until = self.tick + ticks if self.budget is None else min(self.tick + ticks, self.budget)
        while self.tick < until and not self.match_over and not self.finished:
            time.sleep(0.05)
        return {"tick": self.tick, "ticks_left": None if self.budget is None else self.budget - self.tick, "game_over": self.game_over}

    def finish(self):
        """End of the run (the task's collect hook): play out the rest of the budget with no commands (unless the game
        already ended the match), then refuse every command. Returns the end record. In real time the clock has been
        stopped first, once the run-out at real speed settled (_rt_settle); the rest is played fast."""
        if self.realtime and not self.finished:
            self.check_every = TICKS_PER_MONTH  # no agent left to react: watch once a month (the game still stops at its end)
            if getattr(self, "_tick_cap", None):  # one tick per frame again, so the fast rest plays as in paused runs
                with open(f"/proc/{self.pid}/mem", "r+b") as mem:
                    mem.seek(self.TICKS_DUE_STORE)
                    mem.write(self._tick_cap)
            write_i32(self.pid, SPEED, 1000)
            write_i32(self.pid, int(re.findall(r"draw every at 0x([0-9A-F]+)", _ucp_log(self.pid))[-1], 16), 1000)
        if not self.finished:
            if not self.match_over and self.budget is not None:
                self._run(self.budget - self.tick)
            self._resolve_pending()
            self.finished = True
        return {"tick": self.tick, "months": self._months_done, "game_tick": i32(self.pid, TICK),
                "budget": self.budget, "game_over": self.game_over}

    def _run(self, ticks):
        """Advance exactly `ticks`, stopping on every month boundary to close that month (and, with check_every, on
        every multiple of check_every ticks to watch the lord and the siege, so their events do not depend on how
        the agent splits its advances)."""
        end = self.tick + ticks
        first = self.tick == 0
        while self.tick < end:
            boundary = TICKS_PER_MONTH * (self._months_done + 1)
            stop = min(end, boundary)
            if self.check_every:
                stop = min(stop, (self.tick // self.check_every + 1) * self.check_every)
            advance(stop - self.tick, self.pid)
            if first:
                first = False
                if i32(self.pid, seed_slot_address(self.pid)) != 0:
                    raise RealGameError("the RNG seed was not applied on the first tick")
            # bench-bridge pauses on the first tick decision after the game ends a skirmish: watch there too
            over = self.vs_ai and (i32(self.pid, GAME_OVER) or i32(self.pid, MENU) != MENU_IN_GAME)
            if over or (self.check_every and self.tick % self.check_every == 0):
                self._watch()
            if self.tick == boundary:
                self._close_month()
            if self.match_over:
                break

    def _armies(self, live):
        mine = [u for u in live if u["owner"] == 1 and u["type"] in UNIT_NAMES and u["type"] != UNIT_TYPE["lord"]]
        enemy = [u for u in live if u["owner"] >= 2 and u["owner"] not in self.allies and u["type"] in UNIT_NAMES]
        return mine, enemy

    STALL_TICKS = 200  # missions: soldiers standing still this long, short of the order and not fighting -> order_stalled

    def _note_order(self, cmd, target, unit_ids, target_hp=None, player=1):
        if self.mission:
            live = {u["id"]: u for u in units(self.pid)}
            pos = {i: (live[i]["x"], live[i]["y"], live[i]["hp"]) for i in unit_ids if i in live}
            # an order replaces any earlier order for the same soldiers
            self._orders = [o for o in self._orders if not set(o["last"]) & set(pos)]
            self._orders.append({"tick": self.tick, "player": player, "cmd": cmd, "target": target, "units": len(pos), "last": pos,
                                 "still_since": self.tick, "target_hp": target_hp})

    def _target_hp(self, target, live):
        if "target_id" in target:
            u = live.get(target["target_id"])
            return u["hp"] if u else 0
        b = next((b for b in buildings(self.pid, Terrain(self.pid), self.bt_names) if b["id"] == target["building_id"]), None)
        return b["hp"] if b else 0

    def _check_orders(self, live):
        """Missions, every check_every ticks: an order whose soldiers have all stood still for STALL_TICKS, without losing
        hp or hurting the target, and (a move) more than 4 tiles from where they were sent, was dropped by the game
        (an unreachable tile, a blocked path): an order_stalled event says so, once. An order is done when its soldiers
        arrive, its target dies, or they all die."""
        live = {u["id"]: u for u in live if u["hp"] > 0}  # a dying soldier (hp 0) is not standing still
        keep = []
        for o in self._orders:
            alive = [i for i in o["last"] if i in live]
            if not alive:
                continue
            t = o["target"]
            if "x" in t and all(abs(live[i]["x"] - t["x"]) + abs(live[i]["y"] - t["y"]) <= 4 for i in alive):
                continue  # arrived
            thp = self._target_hp(t, live) if o["target_hp"] is not None else None
            if thp == 0:
                continue  # the target is dead or gone
            busy = any(abs(live[i]["x"] - o["last"][i][0]) + abs(live[i]["y"] - o["last"][i][1]) >= 1
                       or live[i]["hp"] < o["last"][i][2] for i in alive) or len(alive) < len(o["last"]) \
                or (thp is not None and thp < o["target_hp"])
            o["last"] = {i: (live[i]["x"], live[i]["y"], live[i]["hp"]) for i in alive}
            if thp is not None:
                o["target_hp"] = thp
            if busy:
                o["still_since"] = self.tick
            elif self.tick - o["still_since"] >= self.STALL_TICKS:
                self._emit("order_stalled", player=o.get("player", 1), cmd=o["cmd"], ordered_at=o["tick"], units=o["units"], **t,
                           at=[live[alive[0]]["x"], live[alive[0]]["y"]],
                           note="these soldiers stopped short and are not fighting; the game dropped the order "
                                "(unreachable tile or blocked path?)")
                continue
            keep.append(o)
        self._orders = keep

    def _watch(self, live=None):
        """Lord and siege events, read from the unit array: lord_died the first time the run's lord is no longer a live
        unit with hp; siege_arrived when the attackers first exist; siege_defeated when none is left alive."""
        live = live if live is not None else units(self.pid)
        if self._orders:
            self._check_orders(live)
        if self.lord_uid and not self.lord_died and not lord_alive(self.pid, self.lord_uid, live):  # campaign-1 has no lord
            self.lord_died = True
            self._emit("lord_died", player=1)
        for p, uid in self.enemy_lords.items():
            if p not in self.enemy_lords_died and not lord_alive(self.pid, uid, live, player=p):
                self.enemy_lords_died.add(p)
                self._emit("enemy_lord_died", player=p)
                if self._mvm_paused and p == 2:
                    self._emit("lord_died", player=p)
        if self.mission and not self.match_over and (i32(self.pid, GAME_OVER) or i32(self.pid, MENU) != MENU_IN_GAME):
            # The game ended the mission. Trail missions end like a skirmish (gameOver; the game's winner check 0x486600
            # marks the winners in WINNERS); a won campaign mission leaves the match for the next mission's book page.
            self.match_over = True
            if not i32(self.pid, GAME_OVER):  # a campaign mission: the stats screen (menu 29) comes first, then the next page
                try:
                    wait_for(lambda: i32(self.pid, MENU) not in (MENU_IN_GAME, 29), 60, "the game to leave the stats screen")
                except RealGameError:
                    pass
            menu = i32(self.pid, MENU)
            won = (i32(self.pid, WINNERS + 2) & 0xFFFF) == 1 if i32(self.pid, GAME_OVER) else menu == MENU_NEXT_MISSION
            self.game_over = "match won" if won else "match lost"
            self._emit("match_end", result="won" if won else "lost", game_over_flag=i32(self.pid, GAME_OVER), menu=menu,
                       winners=[i32(self.pid, WINNERS + 2 * p) & 0xFFFF for p in range(1, 9)],
                       game_score=skirmish_score(self.pid))
        if self.skirmish and not self.match_over and i32(self.pid, GAME_OVER):
            # A skirmish ends when a lord dies: the game sets gameOver and shows its end screen, after which it only
            # crawls on (~13 ticks/s, nothing left to play). The run ends here, at a tick on the check grid.
            self.match_over = True
            won = not self.lord_died and len(self.enemy_lords_died) == len(self.enemy_lords)
            self.game_over = "match won" if won else "match lost"
            self._emit("match_end", winner=1 if won else sorted(set(self.enemy_lords) - self.enemy_lords_died) or None,
                       result="won" if won else "lost", game_score=skirmish_score(self.pid))
        if self.siege:
            _, enemy = self._armies(live)
            if self.siege_state is None and enemy:
                self.siege_state = "arrived"
                kinds = [UNIT_NAMES[u["type"]] for u in enemy]
                self._emit("siege_arrived", attackers=len(enemy), units={k: kinds.count(k) for k in sorted(set(kinds))})
            elif self.siege_state == "arrived" and not enemy:
                self.siege_state = "defeated"
                self._emit("siege_defeated")
        return live

    def _close_month(self):
        st = read_state(self.pid)
        now, ate, tax, bribes = delivered(self.pid), eaten(self.pid), tax_receipts(self.pid), bribes_paid(self.pid)
        produced = {f: now[f] - self._last_food[f] for f in FOODS}
        ate_month = {f: ate[f] - self._last_eaten[f] for f in FOODS}
        tax_month, bribes_month = tax - self._last_tax, bribes - self._last_bribes
        live = self._watch()
        mine, enemy = self._armies(live)
        self._last_food, self._last_eaten, self._last_tax, self._last_bribes = now, ate, tax, bribes
        self._months_done += 1
        self._emit("month_end", player=1, month=self._months_done, food_produced=float(sum(produced.values())),
                   produced=produced, food_eaten=float(sum(ate_month.values())), eaten=ate_month,
                   tax_receipts=float(tax_month), bribes_paid=float(bribes_month), gold=float(st["stock"]["gold"]), popularity=st["popularity"],
                   population=st["population"], food_stock=float(sum(st["stock"][f] for f in FOODS)),
                   rations=RATION_NAMES[st["rations"]] if 0 <= st["rations"] <= 4 else st["rations"],
                   tax=st["tax"] - 3, game_tick=st["tick"], army=len(mine), enemy_army=len(enemy),
                   lord_alive=not self.lord_died, **self._enemy_month(live))
        if self._mvm_paused:
            other = read_state(self.pid, player=2)
            self._emit("month_end", player=2, month=self._months_done,
                       gold=float(other["stock"]["gold"]), popularity=other["popularity"],
                       population=other["population"], food_stock=float(sum(other["stock"][f] for f in FOODS)),
                       rations=RATION_NAMES[other["rations"]] if 0 <= other["rations"] <= 4 else other["rations"],
                       tax=other["tax"] - 3, lord_alive=2 not in self.enemy_lords_died)
        # A bench rule for single-player tasks, not a game rule: in referee matches it would end the match for seat 1 only
        # (ladder run, 2026-11-13: castle2 in seat 1 lost its people and the match halted while the game played on).
        if (not self.game_over and not self.mission and not self._mvm_paused and st["population"] == 0
                and self._months_done >= 3):  # no town in campaign-1
            self.game_over = "town abandoned"
            self._emit("game_over", reason=self.game_over)

    def _enemy_month(self, live):
        """Skirmish month fields: the enemy's live soldiers and buildings, and whether every enemy starting lord lives."""
        if not self.vs_ai:
            return {}
        enemy_b = [b for b in buildings(self.pid, Terrain(self.pid), self.bt_names) if b["owner"] in self.enemy_lords]
        out = {"enemy_buildings": len(enemy_b), "enemy_lords_alive": len(self.enemy_lords) - len(self.enemy_lords_died),
               "game_score": skirmish_score(self.pid)}
        if self.mission:  # missions only, so the scored skirmish's month records do not change
            out["enemy_lord_hp"] = {str(l["owner"]): l.get("hp", 0) for l in self._lords(self.enemy_lords, live)}
            lord = next((u for u in live if u["uid"] == self.lord_uid), None) if self.lord_uid else None
            out["lord_hp"] = lord["hp"] if lord and not self.lord_died else 0
        return out

    def _resolve_pending(self):
        self.reservations = ReservationOverlay()
        self._reserved = self.reservations.resources
        mvm = getattr(self, "_mvm_paused", False)
        if mvm:
            self._toggle_overlay.clear()
            before_buildings = {(b["id"], b["uid"]) for b in self._buildings_snapshot}
        self._snapshot_stock()
        if mvm and getattr(self, "_mvm_trade_pending", None):
            after = trade_counters(self.pid)
            before = self._mvm_trade_before
            remaining = {}
            totals = {}
            for entry in self._mvm_trade_pending:
                key = (entry["direction"], entry["player"] * 32 + entry["resource"])
                totals[key] = totals.get(key, 0) + entry["lots"]
            for (direction, index), total in totals.items():
                delta = (after[direction][index] - before[direction][index]) & 0xffffffff
                if delta > total:
                    raise RealGameError("trade completion counter exceeds queued lots")
            sale_totals = {}
            for entry in self._mvm_trade_pending:
                if entry["direction"] == 1:
                    index = entry["player"] * 32 + entry["resource"]
                    sale_totals[index] = sale_totals.get(index, 0) - entry["qty"]
            for entry in self._mvm_trade_pending:
                key = (entry["direction"], entry["player"] * 32 + entry["resource"])
                if key not in remaining:
                    direction, index = key
                    remaining[key] = (after[direction][index] - before[direction][index]) & 0xffffffff
                completed = min(entry["lots"], remaining[key])
                remaining[key] -= completed
                sold = None
                ambiguous = False
                if entry["direction"] == 1:
                    total_sold = (after[2][key[1]] - before[2][key[1]]) & 0xffffffff
                    if total_sold == sale_totals[key[1]] and ((after[1][key[1]] - before[1][key[1]]) & 0xffffffff) == totals[key]:
                        sold = -entry["qty"]
                    elif sum(1 for e in self._mvm_trade_pending if e["direction"] == 1 and e["player"] * 32 + e["resource"] == key[1]) == 1:
                        sold = total_sold
                    else:
                        ambiguous = True
                # This receipt belongs to the specific accepted order in the referee queue.
                receipt = entry["receipt"]
                receipt.update(completed=completed, lots=entry["lots"])
                if sold is not None:
                    receipt["sold_qty"] = sold
                if completed < entry["lots"] or ambiguous or (sold is not None and sold != -entry["qty"]):
                    reason = ("sold quantity cannot be attributed to individual orders" if ambiguous else
                              f"the game sold {sold} of {-entry['qty']} requested" if sold is not None and sold != -entry["qty"] else
                              f"the game did not complete this trade: {completed} of {entry['lots']} lots")
                    receipt["error"] = reason
                    self._emit("trade_refused", player=entry["player"], good=entry["good"], qty=entry["qty"],
                               completed=completed, lots=entry["lots"], reason=reason,
                               **({"sold_qty": sold} if sold is not None else {}))
            self._mvm_trade_pending = []
        if not self._pending and not self._pending_demolish and not self._pending_walls:
            return
        t = Terrain(self.pid)
        pending_orders = getattr(self, "_mvm_pending_orders", {})
        for pending in self._pending_walls:
            kind, line, player = pending
            built = sum(1 for x, y in line if t.logic[t.tile(x, y)] & L_WALL)
            if built < len(line):
                self._emit("build_refused", building=kind, x=line[0][0], y=line[0][1], tiles=len(line), built=built,
                           **({"player": player, "_order": pending_orders.get(id(pending))}
                              if getattr(self, "_mvm_paused", False) else {}))
        self._pending_walls = []
        self.reservations.walls = self._pending_walls
        if mvm and self._pending:
            new_buildings = {b["id"]: b for b in self._buildings_snapshot
                             if (b["id"], b["uid"]) not in before_buildings}
            candidates = {}
            for pending in self._pending:
                building, x, y, player = pending
                if id(pending) not in pending_orders or building not in BUILDINGS:
                    continue
                size = footprint(building)[1]
                ids = {t.building[j] for dy in range(size) for dx in range(size)
                       if (j := t.tile(x + dx, y + dy)) is not None and t.building[j] > 0}
                candidates[id(pending)] = [bid for bid in sorted(ids)
                                           if (b := new_buildings.get(bid)) is not None
                                           and b["owner"] == player and BT_OF.get(b["type"]) == BT_OF[building]]
            matches = {}
            matched_buildings = set()
            # Give exact recorded origins priority across the entire batch. Farm footprints can be sparse,
            # so a missing exact origin still falls back to an unmatched identity in the requested footprint.
            for pending in self._pending:
                _, x, y, _ = pending
                match = next((bid for bid in candidates.get(id(pending), ()) if bid not in matched_buildings
                              and (new_buildings[bid]["x"], new_buildings[bid]["y"]) == (x, y)), None)
                if match is not None:
                    matches[id(pending)] = match
                    matched_buildings.add(match)
            for pending in self._pending:
                match = next((bid for bid in candidates.get(id(pending), ()) if bid not in matched_buildings), None)
                if id(pending) not in matches and match is not None:
                    matches[id(pending)] = match
                    matched_buildings.add(match)
        for pending in self._pending:
            building, x, y, player = pending
            i = t.tile(x, y)
            if mvm and id(pending) in pending_orders and building in BUILDINGS:
                placed = id(pending) in matches
            else:
                placed = i is not None and t.building[i] > 0
            if not placed:
                reason = game_refuses(building, x, y, self.pid, player=player)  # asked again now: usually a unit walked onto the spot
                self._emit("build_refused", building=building, x=x, y=y,
                           reason=place_reason(reason) if reason is not None else "the spot was not free when time moved",
                           **({"player": player, "_order": pending_orders.get(id(pending))}
                              if getattr(self, "_mvm_paused", False) else {}))
        self._pending = []
        self.reservations.tiles = self._pending
        left = {(b["id"], b["uid"]) for b in buildings(self.pid, t, self.bt_names)}
        for pending in self._pending_demolish:
            bid, uid, kind = pending
            if (bid, uid) in left:
                order = pending_orders.get(id(pending)) if mvm else None
                self._emit("demolish_refused", building_id=bid, type=kind,
                           **({"player": order[0], "_order": order} if order is not None else {}))
        self._pending_demolish = []

    # observation
    def state(self, player=1):
        st = read_state(self.pid, player=player)
        t = Terrain(self.pid)
        live = units(self.pid)
        state = {
            "tick": self.tick, "month": self._months_done, "ticks_per_month": TICKS_PER_MONTH,
            "ticks_left": None if self.budget is None else self.budget - self.tick, "game_over": self.game_over,
            "gold": st["stock"]["gold"], "popularity": st["popularity"], "population": st["population"],
            "housing": st["housing"], "tax": st["tax"] - 3,
            "rations": RATION_NAMES[st["rations"]] if 0 <= st["rations"] <= 4 else st["rations"],
            "stock": st["stock"], "date": {"month": st["month"], "year": st["year"]},
            "buildings": [{k: b[k] for k in ("id", "type", "x", "y", "hp", "max_hp") if k in b} for b in buildings(self.pid, t, self.bt_names) if b["owner"] == player],
            "idle_peasants": idle_peasants(self.pid, player=player),
            "units": [{"id": u["id"], "type": self.unit_names[u["type"]], "owner": u["owner"], "x": u["x"], "y": u["y"], "hp": u["hp"],
                       **self._engine_panel(u, player=player),
                       **({"crew": u["crew"], "max_crew": CREW_SIZE[u["type"]]} if u["type"] in CREW_SIZE and "crew" in u and u["owner"] == player else {})}
                      for u in live if u["type"] in self.unit_names and (u["hp"] > 0 or not self.mission)],
            # missions leave out dying units (hp 0, gone in a few ticks); the scored tasks keep listing them, unchanged
            "lord_alive": not self.lord_died if player == 1 else lord_alive(self.pid, i32(self.pid, LORD_UID + STRIDE * (player - 1)), live=live, player=player),
            **({"enemy": self._enemy_state(t, live), "game_score": skirmish_score(self.pid, player=player)} if self.vs_ai else {}),
            **({"mission": self.mission} if self.mission else {}),
            **({"allies": {"players": sorted(self.allies), "lords": self._lords(self.ally_lords, live),
                           **({"panel": self._allies_panel()} if self.level >= 6 else {})}} if self.allies else {}),
        }

        if getattr(self, "_mvm_paused", False):
            state.update(view.unit_fields(state["units"], player))
        return state

    def _lords(self, lords, live):
        out = []
        for p, uid in lords.items():
            lid = i32(self.pid, LORD_ID + STRIDE * (p - 1))
            u = next((u for u in live if u["id"] == lid and u["uid"] == uid), None)
            alive = p not in self.enemy_lords_died and u is not None and u["hp"] > 0
            out.append({"owner": p, "alive": alive, **({k: u[k] for k in ("id", "x", "y", "hp")} if alive else {})})
        return out

    def _enemy_state(self, t, live):
        """What the player can see of the CPU lords (skirmish shows the whole map): each enemy's lord and buildings."""
        out = {"lords": self._lords(self.enemy_lords, live), "buildings": []}
        out["buildings"] = [{k: b[k] for k in ("id", "type", "x", "y", "owner", "hp", "max_hp")}
                            for b in buildings(self.pid, t, self.bt_names) if b["owner"] in self.enemy_lords]
        return out

    def ascii_map(self):
        return ascii_map(self.pid)
