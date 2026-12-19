"""Deterministic two-seat lockstep referee and signed episode log."""
import hashlib
import hmac
import inspect
import json
import threading
import time
import uuid
from pathlib import Path

try:
    from . import replay_capture, rpc_timing
    from .errors import GameError
except ImportError:
    import replay_capture, rpc_timing
    from errors import GameError


def decide(alive, tick, cap, scores=None, *, draw_at_cap=False, cap_rule=None, health=None, full_health=None):
    dead = [p for p in (1, 2) if not alive[p]]
    if dead:
        return {"reason": "both lords dead" if len(dead) == 2 else "lord dead", "winner": None if len(dead) == 2 else 3 - dead[0]}
    if cap is None or cap_rule == "lord_death" or tick < cap:
        return None
    if cap_rule == "lord_health":
        if health is None or full_health is None or any(type(health[p]) is not int or type(full_health[p]) is not int or health[p] <= 0 or full_health[p] <= 0 for p in (1, 2)):
            raise ValueError("positive integer lord health and starting health are required")
        delta = health[1] * full_health[2] - health[2] * full_health[1]
        return {"reason": "lord health", "winner": None if 20 * abs(delta) <= full_health[1] * full_health[2] else (1 if delta > 0 else 2), "tiebreak": "lord_health"}
    if cap_rule is not None:
        raise ValueError(f"unknown cap rule: {cap_rule}")
    if draw_at_cap or scores is None:
        return {"reason": "tick cap", "winner": None}
    a, b = scores[1], scores[2]
    return {"reason": "tick cap", "winner": None if 20 * abs(a - b) <= max(abs(a), abs(b)) else (1 if a > b else 2)}


class Log:
    def __init__(self, path, key):
        self.path, self.key = Path(path), key
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.f = self.path.open("x", encoding="utf-8")
        self.prev, self.seq, self.events = "", 0, []

    def write(self, kind, **data):
        entry = {"seq": self.seq, "prev": self.prev, "kind": kind, **data}
        mac = hmac.new(self.key, json.dumps(entry, sort_keys=True).encode(), hashlib.sha256).hexdigest()
        entry["mac"] = mac
        self.f.write(json.dumps(entry, sort_keys=True) + "\n")
        self.f.flush()
        self.prev, self.seq = mac, self.seq + 1
        if kind == "event":
            self.events.append({k: v for k, v in entry.items() if k not in ("prev", "mac", "kind")})
        return entry

    def close(self):
        self.f.close()


# How both seats' accepted orders are interleaved when the shared effect buffer is flushed before time moves.
# Stamped as `flush_order` in every start record. A log without the stamp was flushed in "arrival" order (lock
# arrival of the two seats' submits, which is thread scheduling), and replay asks the bridge for that order back.
FLUSH_ORDER = "alternate-by-slice"
FLUSH_ORDERS = ("arrival", FLUSH_ORDER)
FLUSH_ORDER_ENV = "BENCH_FLUSH_ORDER"  # read by bridge/server.py; set by env.container.BridgeContainer(flush_order=)


# What each seat may queue in a slice. Stamped as `admission` in every start record. "by-slice": the order cap is fixed
# when the slice opens (an early end_turn hint only shortens the slice), and placement claims of the two seats that
# share a tile are decided before the flush by the slice's seat priority (flush_seats). A log without the stamp was
# played under "arrival": the cap followed the lowest end_turn hint received so far, and a claim on a tile the other
# seat had already queued this slice was refused at submit, so both depended on which submit arrived first.
ADMISSION = "by-slice"
ADMISSIONS = ("arrival", ADMISSION)
ADMISSION_ENV = "BENCH_ADMISSION"  # read by bridge/server.py; set by env.container.BridgeContainer(admission=)


def flush_seats(rule, slice_number):
    """Seat priority for one slice's flush, or None to keep arrival order. Seat 1 first on even slices, 2 on odd."""
    if rule == "arrival":
        return None
    return (1, 2) if slice_number % 2 == 0 else (2, 1)


def match_order_cap(ticks):
    return max(2, (12 * ticks + 199) // 200)


def match_own_half(keeps, player, x, y):
    a, b = keeps[player], keeps[3-player]
    return (x-a[0])**2 + (y-a[1])**2 <= (x-b[0])**2 + (y-b[1])**2


def nearest_legal_point(keeps, player, x, y):
    """Closest own-half coordinate by squared distance, then x, then y. Ignores terrain."""
    if set(keeps) != {1, 2}:
        raise GameError("nearest_legal_point requires two keeps")
    rows = _site_region(keeps, player)
    candidates = ((max(lo, min(x, hi)), row) for row, (lo, hi) in rows.items())
    return min(candidates, key=lambda p: ((p[0] - x)**2 + (p[1] - y)**2, *p))


def _site_region(keeps, player):
    """Inclusive row bounds for match_own_half, including ties for both seats."""
    ax, ay = keeps[player]
    bx, by = keeps[3-player]
    # Expand the squared distances and cancel x². Each row satisfies dx*x <= rhs.
    dx = 2 * (bx - ax)
    region = {}
    for y in range(400):
        rhs = bx*bx - ax*ax + (y - by)**2 - (y - ay)**2
        lo, hi = 0, 399
        if dx > 0:
            hi = min(hi, rhs // dx)
        elif dx < 0:
            lo = max(lo, -((-rhs) // dx))  # ceil(rhs / dx), without floats
        elif rhs < 0:
            continue
        if lo <= hi:
            region[y] = (lo, hi)
    return region


def disable_pvp_ai(game, scenario):
    """Disable the built-in second-seat AI before PvP setup or play."""
    if not hasattr(game, "pid") or scenario.get("mvm", scenario).get("ai_seat") is not None:
        return
    try:
        from . import memory
    except ImportError:
        import memory
    for address, value in ((0x0191DE7C + 8, 0),
                           (0x0115BDF8 + 2 * memory.STRIDE + 0x2300, 0),
                           (0x0191DE10 + 8, 2)):
        memory.ui_write(address, value, pid=game.pid)


class MatchReferee:
    """Serialize both players' submissions and advance only once both are ready."""
    READS = frozenset({"state", "events", "look", "ascii_map", "find_sites", "nearest_legal_point", "report", "building_info", "commands"})
    PEACE_REFUSED = frozenset({"attack", "attack_building", "attack_ground", "attack_wall", "dig_tunnel", "throw_cow", "set_ladder", "fill_moat"})

    def __init__(self, game, scenario, seed, key, data_dir, *, timeout=180, game_factory=None, scenario_loader=None, replay_dir=None, flush_order=FLUSH_ORDER, admission=ADMISSION):
        if flush_order not in FLUSH_ORDERS:
            raise ValueError(f"flush_order must be one of {FLUSH_ORDERS}")
        if admission not in ADMISSIONS:
            raise ValueError(f"admission must be one of {ADMISSIONS}")
        self.game, self.scenario, self.seed, self.key = game, scenario, seed, key
        self.flush_order, self.admission = flush_order, admission
        self.data_dir, self.timeout = Path(data_dir), timeout
        self.replay_dir = Path(replay_dir) if replay_dir is not None else self.data_dir  # the server keeps them apart
        self.game_factory, self.scenario_loader = game_factory, scenario_loader
        self.condition = threading.Condition(threading.RLock())
        self.tokens = {p: hmac.new(key, f"mvm-player-{p}".encode(), hashlib.sha256).hexdigest() for p in (1, 2)}
        self.log = None
        self._initialize()

    def _initialize(self):
        cfg = self.scenario.get("mvm", self.scenario)
        self.ai_seat = cfg.get("ai_seat")
        if self.ai_seat not in (None, 2):
            raise ValueError("ai_seat must be 2")
        self.slice_ticks = cfg.get("slice_ticks", 200)
        self.alert_min_ticks = cfg.get("alert_min_ticks", 100)
        if type(self.slice_ticks) is not int or self.slice_ticks < 1 or type(self.alert_min_ticks) is not int or self.alert_min_ticks < 0:
            raise ValueError("invalid slice or alert interval")
        self.peace = cfg.get("peace_ticks", 0)
        self.slice, self.over = 0, None
        self.ready = {2} if self.ai_seat else set()
        self.hints = {1: self.slice_ticks, 2: self.slice_ticks}
        self.queues, self.results = {1: [], 2: []}, {}
        self._new_slice_admission()
        self.timeouts = {1: 0, 2: 0}
        self.opened = None
        self.cameras = {}
        self.seen_regions = {1: [], 2: []}
        self.selections = {1: [], 2: []}
        self.full_hp = {1: {}, 2: {}}
        self.keeps = getattr(self.game, "keeps", {})
        self.start_health = None
        self.game._mvm_own_claims = self.admission != "arrival"  # Game._taken: check placements against own claims only
        if hasattr(self.game, "pid"):
            disable_pvp_ai(self.game, self.scenario)
            try:
                from . import memory, view
            except ImportError:
                import memory, view
            terrain = memory.Terrain(self.game.pid)
            self.keeps = {b["owner"]: (b["x"], b["y"]) for b in memory.buildings(self.game.pid, terrain, self.game.bt_names) if b["type"] == "keep" and b["owner"] in (1, 2)}
            if set(self.keeps) != {1, 2}:
                raise GameError("referee requires both keeps")
            self.lord_uids = {p: memory.i32(self.game.pid, memory.LORD_UID + memory.STRIDE * (p - 1)) for p in (1, 2)}
            self.cameras = {p: view.Camera.from_game(self.game, self.keeps[p]) for p in (1, 2)}
            self._reset_seen_regions()
            self._result()
            if not hasattr(self.game, "match_result"):
                self._summary_baseline = {p: self._summary_counters(p) for p in (1, 2)}
                self._fort_peak = {1: 0, 2: 0}
                self._fort_self_removed = {1: 0, 2: 0}
                self._was_enclosed = {1: False, 2: False}
                self._update_forts()
        self.log = Log(self.data_dir / f"episode-{uuid.uuid4().hex}.jsonl", self.key)
        scenario_name = self.scenario.get("scenario_name")
        scenario_sha256 = self.scenario.get("scenario_sha256") or hashlib.sha256(
            json.dumps(self.scenario, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
        self.log.write("start", scenario=self.scenario, seed=self.seed, tick=self.game.tick,
                       tick_budget=self.game.budget, scenario_name=scenario_name, scenario_sha256=scenario_sha256,
                       flush_order=self.flush_order, admission=self.admission, **(self.game.pins() if hasattr(self.game, "pins") else {}))
        # Unsigned spectator replay, set up only after the signed start record exists. Each frame carries the fingerprint
        # signed for its slice. It never touches the log, replies or results; a setup failure just means no replay.
        self.capture = None
        if replay_capture.enabled():
            try:
                self.capture = replay_capture.ReplayCapture(
                    self.replay_dir / ("replay-" + self.log.path.name.removeprefix("episode-")), getattr(self.game, "pid", None),
                    self.scenario, self.seed, getattr(self.game, "budget", None))
            except Exception:
                self.capture = None

    def player(self, request):
        auth = request.headers.get("authorization", "")
        token = auth[7:] if auth.startswith("Bearer ") else ""
        return next ( (p for p, t in self.tokens.items() if token and hmac.compare_digest(token, t)), None)

    def _result(self):
        if hasattr(self.game, "match_result"):
            return self.game.match_result()
        try:
            from . import world
        except ImportError:
            import world
        live = world.units(self.game.pid)
        ids = self.lord_uids
        alive = {p: world.lord_alive(self.game.pid, ids[p], live=live, player=p) for p in (1, 2)}
        hp = {p: next((u["hp"] for u in live if u["uid"] == ids[p] and u["owner"] == p), 0) for p in (1, 2)}
        if self.start_health is None and all(alive.values()):
            self.start_health = dict(hp)
        cfg = self.scenario.get("mvm", self.scenario)
        outcome = decide(alive, self.game.tick, self.game.budget, cap_rule=cfg.get("cap_rule", "lord_health"), health=hp, full_health=self.start_health)
        if outcome:
            outcome["health"] = {str(p): hp[p] for p in (1, 2)}
            outcome["full_health"] = {str(p): self.start_health[p] for p in (1, 2)} if self.start_health else None
        return outcome

    def _summary_counters(self, player):
        try:
            from . import memory
        except ImportError:
            import memory
        pid = getattr(self.game, "pid", None)
        def read(fn):
            try:
                return fn() if pid is not None else 0
            except (OSError, ValueError, KeyError, RuntimeError, AttributeError, GameError):
                return 0
        return {"tax": read(lambda: memory.tax_receipts(pid, player)),
                "bribes": read(lambda: memory.bribes_paid(pid, player)),
                "delivered": read(lambda: sum(memory.delivered(pid, player).values())),
                "kills": read(lambda: memory.i32(pid, memory.SK_KILL_POINTS + 4 * player))}

    def _update_forts(self, removed=None):
        try:
            from . import memory
        except ImportError:
            import memory
        terrain = memory.Terrain(self.game.pid)
        buildings = memory.buildings(self.game.pid, terrain, self.game.bt_names)
        forts, enclosed = memory.fort_snapshot(self.game.pid, terrain, buildings, self.keeps)
        if removed:
            for p in (1, 2):
                self._fort_self_removed[p] += sum(self._forts[p].get(k, 0) for k in removed[p] if k not in forts[p])
        self._forts, self._enclosed = forts, enclosed
        for p in (1, 2):
            self._fort_peak[p] = max(self._fort_peak[p], sum(forts[p].values()))
            self._was_enclosed[p] |= enclosed[p]

    def _match_summary(self):
        try:
            from . import memory
        except ImportError:
            import memory
        pid = self.game.pid
        live = memory.units(pid)
        summary = {}
        for p in (1, 2):
            state = memory.read_state(pid, p)
            counters, base = self._summary_counters(p), self._summary_baseline[p]
            army, siege = memory.army_values(live, p)
            lord = next((u for u in live if u["uid"] == self.lord_uids[p] and u["owner"] == p), None)
            fort = sum(self._forts[p].values())
            stock = state["stock"]
            summary[str(p)] = {"lord_hp": max(0, lord["hp"]) if lord else 0,
                "lord_max_hp": self.start_health[p] if self.start_health else 0,
                "army_gold": army, "siege_gold": siege, "kill_points": max(0, counters["kills"] - base["kills"]),
                "fort_gold": fort, "fort_damage_taken": max(0, self._fort_peak[p] - self._fort_self_removed[p] - fort),
                "enclosed": self._enclosed[p], "was_enclosed": self._was_enclosed[p],
                "gold": max(0, stock["gold"]),
                "stock_sell_gold": sum((max(0, amount) * memory.i32(pid, memory.PRICES + 8 * res + 4)) // 5
                                       for name, amount in stock.items()
                                       if name != "gold"
                                       and memory.i32(pid, memory.TRADEABLE + 4 * (8 if (res := memory.GOODS[name]) == 7 else res)) != 0),
                "tax_net": max(0, counters["tax"] - base["tax"] - counters["bribes"] + base["bribes"]),
                "food_delivered": max(0, counters["delivered"] - base["delivered"]),
                "population": state["population"], "popularity": state["popularity"]}
        return summary

    def _flush_events(self):
        pending = list(self.game.events)
        self.game.events.clear()
        return [self.log.write("event", **{k: v for k, v in event.items() if k not in ("seq", "prev", "mac", "kind")})
                for event in pending]

    def _observation(self, player):
        try:
            from . import memory
        except ImportError:
            import memory
        terrain = memory.Terrain(self.game.pid)
        live = memory.units(self.game.pid)
        buildings = memory.buildings(self.game.pid, terrain, self.game.bt_names)
        own = {(u["id"], u["uid"]): u for u in live if u["owner"] == player and u["type"] in memory.UNIT_NAMES}
        own_buildings = {(b["id"], b["uid"]): b for b in buildings if b["owner"] == player}
        enemies = {(u["id"], u["uid"]): u for u in live if u["owner"] == 3-player and u["hp"] > 0 and u["type"] in memory.UNIT_NAMES}
        threats = {k: u for k, u in enemies.items() if match_own_half(self.keeps, player, u["x"], u["y"]) and any((u["x"]-b["x"])**2 + (u["y"]-b["y"])**2 <= 400 for b in own_buildings.values())}
        stock = memory.read_state(self.game.pid, player=player)["stock"]
        return {"units": own, "buildings": own_buildings, "enemies": enemies, "threats": threats,
                "lord": memory.lord(self.game.pid, player=player), "food": sum(stock[f] for f in memory.FOODS),
                "engines": {(u["id"], u["uid"]) for u in live if u["owner"] == player and u["hp"] > 0 and u["type"] in memory.ENGINE_NAMES}}

    @staticmethod
    def _alerts(previous, now, *, keeps=None, player=None, demolished=()):
        try:
            from . import memory
        except ImportError:
            import memory
        alerts = []
        for key in now["threats"].keys() - previous["threats"].keys():
            unit, old = now["threats"][key], previous["enemies"].get(key)
            if old and (old["x"], old["y"]) != (unit["x"], unit["y"]):
                alerts.append(f"Enemy soldier entered territory: id {unit['id']} type {memory.UNIT_NAMES.get(unit['type'], unit['type'])}")
        if previous["lord"] and (not now["lord"] or now["lord"]["hp"] < previous["lord"]["hp"]):
            alerts.append("Own lord damaged")
        for key, unit in previous["units"].items():
            if (unit["type"] != memory.UNIT_TYPE["lord"] and key in now["units"]
                    and now["units"][key]["hp"] < unit["hp"]
                    and (keeps is None or match_own_half(keeps, player, unit["x"], unit["y"]))):
                alerts.append(f"Own soldier damaged: id {unit['id']} type {memory.UNIT_NAMES.get(unit['type'], unit['type'])}")
        for key, building in previous["buildings"].items():
            if key not in now["buildings"]:
                if key in demolished:
                    continue
                alerts.append("Own building destroyed")
                break
            if now["buildings"][key]["hp"] < building["hp"]:
                alerts.append("Own building damaged")
                break
        if previous["food"] > 0 and now["food"] <= 0:
            alerts.append("Granary empty")
        if now["engines"] - previous["engines"]:
            alerts.append("Siege engine appeared")
        return alerts

    def _reset_seen_regions(self):
        self.seen_regions = {
            p: ([dict(self.cameras[p].region)] if p in self.cameras and hasattr(self.cameras[p], "region") else [])
            for p in (1, 2)
        }

    def _seen_contains(self, player, x, y):
        camera = self.cameras[player]
        if camera.contains(x, y):
            return True
        for region in self.seen_regions.get(player, ()):
            a, b = region.get(y, (1, 0))
            if a <= x <= b:
                return True
        return False

    def _seen_building_ids(self, player, terrain):
        camera = self.cameras[player]
        seen = set(camera.building_ids(terrain))
        for region in self.seen_regions.get(player, ()):
            for y, (a, b) in region.items():
                for x in range(a, b + 1):
                    tile = terrain.tile(x, y)
                    if tile is not None and terrain.building[tile] > 0:
                        seen.add(terrain.building[tile])
        return seen

    def _check_half(self, player, points, message):
        if self.keeps:
            for x, y in points:
                if not match_own_half(self.keeps, player, x, y):
                    point = nearest_legal_point(self.keeps, player, x, y)
                    raise GameError(f"{message}; nearest legal point on your side: {point}")

    def _validate_order(self, player, cmd, args):
        try:
            from . import memory
        except ImportError:
            import memory
        points = []
        if cmd == "build":
            name = args["building"]
            size = 1 if name in memory.MOUNTS or name in getattr(self.game, "decorations", {}) else memory.footprint(name)[1]
            x, y = args["x"], args["y"]
            points = [(x, y), (x + size - 1, y), (x, y + size - 1), (x + size - 1, y + size - 1)]
        elif cmd in ("build_wall", "plan_moat"):
            points = [(args["x1"], args["y1"]), (args["x2"], args["y2"])]
        elif cmd == "dig_moat":
            points = [(args["x"], args["y"])]
        if cmd == "build_siege" and self.game.tick < self.peace:
            size = memory.footprint(args["engine"])[1]
            x, y = args["x"], args["y"]
            points = [(x, y), (x + size - 1, y), (x, y + size - 1), (x + size - 1, y + size - 1)]
        self._check_half(player, points, "building or works must stay entirely in your own half")
        if self.game.tick < self.peace:
            if cmd in self.PEACE_REFUSED:
                raise GameError("peace time: attacks are not allowed")
            points = ([(args["x"], args["y"])] + [tuple(p) for p in args.get("waypoints", [])]) if cmd == "move" else ([tuple(p) for p in args.get("points", [])] if cmd == "patrol" else [])
            self._check_half(player, points, "peace time: movement must stay in your own half")
        if self.cameras and cmd in ("attack", "attack_building"):
            target, building = args.get("target_id"), args.get("building_id")
            if (target is None) == (building is None):
                raise GameError("give exactly one of target_id or building_id")
            if target is not None:
                allowed = {u["id"] for u in memory.units(self.game.pid) if u["owner"] not in (0, player) and self._seen_contains(player, u["x"], u["y"])}
                if target not in allowed:
                    raise GameError("target is not a visible enemy unit")
            else:
                terrain = memory.Terrain(self.game.pid)
                seen = self._seen_building_ids(player, terrain)
                allowed = {b["id"] for b in memory.buildings(self.game.pid, terrain, self.game.bt_names) if b["owner"] not in (0, player) and b["id"] in seen}
                if building not in allowed:
                    raise GameError("target is not a visible enemy building")

    def _new_slice_admission(self):
        # Seat-local paused state at each seat's first order, each accepted order's call, and this slice's contests.
        self._openings, self._calls, self._contest_events = {}, {}, []

    def _order_cap(self):
        return match_order_cap(self.slice_ticks if self.admission != "arrival" else min(self.hints.values()))

    def _run_order(self, player, index, input_seq, method, args):
        """Run one accepted order's game method: tag its buffered effects with the seat and map its queued placements
        (and demolitions) to (seat, queue index) for refusal events."""
        pending_before = {id(item) for name in ("_pending", "_pending_walls", "_pending_demolish")
                          for item in getattr(self.game, name, ())}
        buffer = getattr(self.game, "effect_buffer", None)
        if buffer is not None:
            buffer.tag = (player, input_seq)  # every effect this order buffers is this seat's
        try:
            value = method(**args, player=player)
        finally:
            if buffer is not None:
                buffer.tag = None
        pending_orders = getattr(self.game, "_mvm_pending_orders", None)
        if pending_orders is None:
            pending_orders = self.game._mvm_pending_orders = {}
        for name in ("_pending", "_pending_walls", "_pending_demolish"):
            for item in getattr(self.game, name, ()):
                if id(item) not in pending_before:
                    pending_orders[id(item)] = (player, index)
        return value

    def _resolve_claims(self, current):
        """Admission "by-slice", before the flush. Where the two seats' queued placements share a tile that would be new
        construction, the seat with priority this slice (flush_seats parity under the current rule, whatever flush_order
        the referee runs) keeps its claims, and each order of the other seat claiming one of those tiles is refused as
        contested, whole order.

        One rule, in passes: each pass rewinds the losing seat to its slice-opening state and runs every one of its
        accepted orders again in submission order, except the confirmed overlaps, which are the only thing a pass carries
        to the next. Its orders' stock, wall carry, dispatch arguments and receipts are then what they would have been had
        the overlapping orders never been sent. A pass that finds a new overlap (a partial wall that now covers a won
        tile) adds it and starts again; the pass that finds none is final, and an order it refuses (a sale of stock the
        lost wall no longer reserves) fails with a null flush index. Each contest is signed as a build_refused event once
        the passes are stable, before the flush, so a later dispatch fault cannot erase it."""
        claims = getattr(self.game, "_claims", None)
        orders = getattr(self.game, "_mvm_pending_orders", None)
        if claims is None or not orders:
            return
        first = flush_seats(FLUSH_ORDER, current)[0]
        seat = 3 - first
        reason = f"contested: seat {first} has priority on slice {current} and claimed a tile of it"
        lost = {}
        while True:
            held = {tile for _, owner, tiles in claims(new_only=True) if owner == first for tile in tiles}
            found = {}
            for item, owner, tiles in claims(new_only=True):
                if owner == seat and id(item) in orders and not held.isdisjoint(tiles):
                    found.setdefault(orders[id(item)], item)
            if not found:
                break
            lost.update(found)
            self.game._rewind_seat(seat, self._openings[seat], orders)
            for key in [k for k, v in orders.items() if v[0] == seat]:
                del orders[key]
            for index, (_, _, result) in enumerate(self.queues[seat]):
                result.pop("error", None)
                if (seat, index) in lost:
                    result.update(ok=False, error=reason)
                    continue
                method, args = self._calls[seat, index]
                try:
                    result.update(ok=True, result=self._run_order(seat, index, result["input_seq"], method, args))
                except Exception as exc:  # final only if this pass is: the next one starts from the opening again
                    result.update(ok=False, result=None, error=f"refused when re-run after a contest: {exc}")
        if not lost:
            return
        # The rewind appended the seat's effects after the other seat's: put every effect back in input order (setup
        # first), which flush_order "arrival" dispatches as is and order_by_seat regroups by seat, each seat's order kept.
        buffer = getattr(self.game, "effect_buffer", None)
        if buffer is not None:
            buffer.effects.sort(key=lambda effect: -1 if effect[3] is None else effect[3][1])
        for (owner, index), item in sorted(lost.items()):
            x, y = item[1:3] if len(item) == 4 else item[1][0]
            self._contest_events.append(self.log.write("event", type="build_refused", tick=self.game.tick, player=owner,
                                                       building=item[0], x=x, y=y, reason=reason))

    @staticmethod
    def _public_result(result):
        # Use the final receipt, including any re-run after a contested placement.
        item = {k: v for k, v in result.items() if k != "input_seq"}
        if isinstance(item["result"], dict) and item["result"].get("converted_to_move"):
            item["converted_to_move"] = True
        return item

    def _resolve(self):
        current, before = self.slice, self.game.tick
        requested = min(*self.hints.values()) if self.game.budget is None else min(*self.hints.values(), max(0, self.game.budget - before))
        alerts = {1: None, 2: None}
        emitted_alerts = set()
        try:
            flush_index = {}
            if requested:
                if self.admission != "arrival":
                    self._resolve_claims(current)
                buffer = getattr(self.game, "effect_buffer", None)
                if buffer is not None:
                    seats = flush_seats(self.flush_order, current)
                    if seats:
                        buffer.order_by_seat(seats)
                    buffer.attempted = []
                def dispatched():
                    # Each order's position in the real flush, by its first dispatched (or attempted) effect. None: no
                    # effect of the order was dispatched (it made none, or an earlier effect failed and it never ran).
                    tags = getattr(buffer, "attempted", ())
                    return {tag: i for i, tag in enumerate(dict.fromkeys(t for t in tags if t is not None))}
                try:
                    self.game.flush_deferred_effects()
                    flush_index = dispatched()
                except Exception as exc:
                    flush_index = dispatched()
                    for player in (1, 2):
                        for index, (cmd, _, result) in enumerate(self.queues[player]):
                            self.log.write("command", player=player, slice=current, tick=self.game.tick,
                                           cmd=cmd, input_seq=result["input_seq"], queue_order=result["queue_order"],
                                           flush_index=flush_index.get((player, result["input_seq"])), stage="exec", ok=False,
                                           error=str(exc) if result["ok"] else result["error"])
                    raise
                observations = {p: self._observation(p) for p in (1, 2)} if hasattr(self.game, "pid") else None
                demolished = {(building_id, uid) for building_id, uid, _ in getattr(self.game, "_pending_demolish", ())}
                def observe():
                    if observations is not None:
                        for p in (1, 2):
                            now = self._observation(p)
                            for text in self._alerts(observations[p], now, keeps=self.keeps, player=p, demolished=demolished):
                                if alerts[p] is None:
                                    alerts[p] = text
                                if (p, text) not in emitted_alerts:
                                    emitted_alerts.add((p, text))
                                    self.game.events.append({"type": "match_alert", "tick": self.game.tick, "player": p, "text": text})
                            observations[p] = now
                    outcome = self._result()
                    if outcome:
                        self.over = outcome
                        return True
                    return self.game.tick - before >= self.alert_min_ticks and any(alerts[p] for p in (1, 2) if p != self.ai_seat)
                self.game.advance_observed(requested, observe)
                for event in self.game.events:
                    order = event.pop("_order", None)
                    if event.get("type") in ("build_refused", "demolish_refused") and order is not None:
                        player, index = order
                        result = self.queues[player][index][2]
                        result.update(ok=False, error=event.get("reason", event["type"]))
                if hasattr(self.game, "_mvm_pending_orders"):
                    self.game._mvm_pending_orders.clear()
                for player in (1, 2):
                    for cmd, _, result in self.queues[player]:
                        details = {}
                        if cmd == "trade" and result["result"] is not None:  # None: refused before the flush
                            receipt = result["result"]
                            if "completed" not in receipt:
                                raise GameError("missing trade settlement")
                            details = {k: receipt[k] for k in ("completed", "lots", "sold_qty") if k in receipt}
                            if "error" in receipt:
                                result.update(ok=False, error=receipt["error"])
                        self.log.write("command", player=player, slice=current, tick=self.game.tick,
                                       cmd=cmd, input_seq=result["input_seq"], queue_order=result["queue_order"],
                                       flush_index=flush_index.get((player, result["input_seq"])), stage="exec", ok=result["ok"], error=result.get("error"), **details)
            self.over = self.over or self._result()
            if hasattr(self, "_forts"):
                removed = {1: set(), 2: set()}
                for p in (1, 2):
                    for cmd, _, result in self.queues[p]:
                        if not result["ok"]:
                            continue
                        receipt = result["result"]
                        if cmd == "demolish":
                            removed[p].update(k for k in self._forts[p] if k[0] == "building" and k[1] == receipt["building_id"])
                        elif cmd == "delete_wall":
                            removed[p].add(("wall", receipt["x"], receipt["y"]))
                self._update_forts(removed)
            events = self._contest_events + self._flush_events()
            try:
                from . import view
            except ImportError:
                import view
            snapshot = {"tick": self.game.tick, "state": [self.game.state(player=p) for p in (1, 2)]}
            fingerprint = hashlib.sha256(json.dumps(snapshot, sort_keys=True, default=str).encode()).hexdigest()
            if getattr(self, "capture", None) is not None:  # builds the frame (~1 ms) and queues it; never waits
                try:  # frame() and finish() catch their own faults; this guard keeps any other one out of the match
                    self.capture.frame(current, snapshot, self.over, getattr(self, "_forts", None), fingerprint)
                    if self.over:
                        self.capture.finish()
                except Exception:
                    capture, self.capture = self.capture, None
                    try:
                        capture.retire()  # best effort: let the detached writer exit instead of idling
                    except Exception:
                        pass
            for p in (1, 2):
                if p != self.ai_seat:
                    self.results[current, p] = {"slice": current, "ticks_run": self.game.tick - before, "early_stop": self.game.tick - before < requested and not self.over, "alert": alerts[p], "results": [self._public_result(q[2]) for q in self.queues[p]], "events": [redacted for e in events if (redacted := view.redact_event(e, p)) is not None], "match_over": self.over}
            self.log.write("slice", slice=current, tick=self.game.tick, ticks_run=self.game.tick-before, fingerprint=fingerprint, match_over=self.over)
            if self.over:
                self.log.write("match_end", tick=self.game.tick, outcome=self.over,
                               **({"summary": self._match_summary()} if hasattr(self, "_forts") else {}),
                               **{k: self.over[k] for k in ("health", "full_health") if k in self.over})
        except Exception as exc:
            self.over = {"error": str(exc)}
            self.log.write("match_end", tick=self.game.tick, outcome=self.over)
        self.slice += 1
        self.ready = {2} if self.ai_seat else set()
        self.hints = {1: self.slice_ticks, 2: self.slice_ticks}
        self.queues = {1: [], 2: []}
        self._new_slice_admission()
        self._reset_seen_regions()
        self.opened = None
        self.condition.notify_all()

    def call(self, player, cmd, args):
        if not isinstance(args, dict):
            raise GameError("arguments must be an object")
        timing = rpc_timing.current.get()  # None unless a private ServerTimings dispatched this call
        if timing is not None:
            timing["waiting_ns"] = rpc_timing.perf_counter_ns()
        with self.condition:
            if timing is not None:
                timing["acquired_ns"] = rpc_timing.perf_counter_ns()
            if player not in (1, 2) or player == self.ai_seat:
                raise GameError("invalid player seat")
            if self.over:
                raise GameError(f"match over: {self.over}")
            if player in self.ready:
                raise GameError("turn already ended")
            if cmd == "end_turn":
                hint = args.get("max_ticks", self.slice_ticks)
                if set(args) - {"max_ticks"} or type(hint) is not int or not 1 <= hint <= self.slice_ticks:
                    raise GameError(f"max_ticks must be from 1 to {self.slice_ticks}")
                current = self.slice
                self.hints[player] = hint
                if self.opened is None:
                    self.opened = time.monotonic()
                self.ready.add(player)
                self.log.write("input", player=player, slice=current, cmd=cmd, args=args)
                self.log.write("end_turn", player=player, slice=current, tick=self.game.tick, max_ticks=hint)
                if len(self.ready) == 2:
                    self._resolve()
                while self.slice == current and not self.over:
                    remaining = self.opened + self.timeout - time.monotonic()
                    if remaining <= 0:
                        for p in (1, 2):
                            if p not in self.ready:
                                self.log.write("timeout", player=p, slice=current, tick=self.game.tick)
                                self.ready.add(p)
                        self._resolve()
                        break
                    self.condition.wait(remaining)
                if (current, player) not in self.results:
                    raise GameError(f"match over: {self.over}")
                return self.results.pop((current, player))
            if any(k in args for k in ("player", "tribe", "tribe_id")):
                raise GameError("player identifiers cannot be supplied")
            record = self.log.write("input", player=player, slice=self.slice, cmd=cmd, args=args)
            input_seq = record["seq"]
            if timing is not None:
                timing.update(input_seq=input_seq, _mac=record.get("mac"))
            if cmd == "health":
                if args:
                    raise GameError("health takes no arguments")
                return {"ok": True}
            if cmd == "events":
                if set(args) - {"since", "limit"}:
                    raise GameError("invalid events pagination")
                try:
                    from . import view
                except ImportError:
                    import view
                return view.paginate_events(self.log.events, player, args.get("since", 0), args.get("limit", 50))
            if cmd == "commands":
                try:
                    from .commands import catalog
                except ImportError:
                    from commands import catalog
                if set(args) - {"format"} or args.get("format", "compact") not in ("compact", "openai"):
                    raise GameError("format must be compact or openai")
                return catalog(args.get("format", "compact"), self.scenario)
            try:
                from . import commands
            except ImportError:
                import commands
            try:
                commands.validate(cmd, args)
            except (ValueError, TypeError, GameError) as exc:
                self.log.write("submission", player=player, slice=self.slice, cmd=cmd, input_seq=input_seq, queue_order=None, stage="parse", ok=False, error=str(exc))
                raise GameError(str(exc)) from exc
            if cmd == "nearest_legal_point":
                x, y = nearest_legal_point(self.keeps, player, **args)
                return {"x": x, "y": y}
            if cmd == "report" and args.get("page") == "merit":
                raise GameError("merit report is unavailable in matches")
            if cmd == "select":
                ids = args.get("unit_ids")
                if not isinstance(ids, list):
                    raise GameError("select requires a list of owned unit IDs")
                owned = {u["id"] for u in self.game.state(player=player).get("units", []) if u.get("owner") == player}
                if any(uid not in owned for uid in ids):
                    raise GameError("selection contains a unit not owned by this player")
                self.selections[player] = list(ids)
                return {"selected": list(ids)}
            if self.cameras and cmd in ("state", "look", "ascii_map"):
                try:
                    from . import memory, view
                except ImportError:
                    import memory, view
                camera = self.cameras[player]
                terrain = memory.Terrain(self.game.pid)
                if cmd == "ascii_map":
                    names = {b["id"]: b["type"] for b in memory.buildings(self.game.pid, terrain, self.game.bt_names) if b["owner"] == player}
                    return view.ascii_map(terrain, camera, names, **args)
                if cmd == "look":
                    camera.look(args["x"], args["y"])
                    if hasattr(camera, "region"):
                        self.seen_regions[player].append(dict(camera.region))
                live = memory.units(self.game.pid)
                buildings = memory.buildings(self.game.pid, terrain, self.game.bt_names)
                walls = None
                if hasattr(camera, "walls") and hasattr(memory, "read_bytes") and hasattr(memory, "WALL_OWNER"):
                    try:
                        owners = memory.read_bytes(self.game.pid, memory.TMS + memory.WALL_OWNER, memory.N_TILES)
                        walls = camera.walls(terrain, owners, player)
                    except Exception:
                        walls = None
                if self.start_health and player in self.start_health:
                    lord_kind = next((kind for kind, name in self.game.unit_names.items() if name == "lord"), None)
                    if lord_kind is not None:
                        self.full_hp[player][lord_kind] = self.start_health[player]
                state = view.redact_state(self.game.state(player=player), player, camera, live, buildings, self.game.unit_names, camera.building_ids(terrain), self.full_hp[player], walls=walls)
                state["peace_ticks_left"] = max(0, self.peace - self.game.tick)
                state["order_cap"] = self._order_cap()
                state["orders_remaining"] = max(0, state["order_cap"] - sum(item[1] for item in self.queues[player]))
                return state
            args = dict(args)
            for key in ("unit_ids", "engineer_ids"):
                if key in args and args[key] is None:
                    args[key] = list(self.selections[player])
            if cmd == "find_sites":
                try:
                    from . import memory
                except ImportError:
                    import memory
                args = dict(args)
                near_x, near_y = args.pop("near_x", None), args.pop("near_y", None)
                if (near_x is None) != (near_y is None):
                    raise GameError("near_x and near_y must be supplied together")
                if near_x is not None:
                    args["near"] = (near_x, near_y)
                elif player in self.keeps:
                    args["near"] = self.keeps[player]
                if set(self.keeps) == {1, 2} and (args.get("building") not in memory.SIEGE_ENGINES or self.game.tick < self.peace):
                    if timing is not None:
                        region_start = rpc_timing.perf_counter_ns()
                    args["region"] = _site_region(self.keeps, player)
                    if timing is not None:
                        timing["region_ns"] = rpc_timing.perf_counter_ns() - region_start
                    args["probe_limit"] = None
            method = getattr(self.game, "attack" if cmd == "attack_building" else cmd, None)
            if method is None or cmd.startswith("_") or cmd in {"advance", "advance_observed"}:
                raise GameError(f"unsupported command: {cmd}")
            try:
                inspect.signature(method).bind(**args, player=player)
            except TypeError as exc:
                self.log.write("submission", player=player, slice=self.slice, cmd=cmd, input_seq=input_seq, queue_order=None, stage="parse", ok=False, error=str(exc))
                raise GameError(str(exc)) from exc
            if cmd in self.READS:
                if timing is not None and cmd == "find_sites":
                    timing["search_started_ns"] = started = rpc_timing.perf_counter_ns()
                    try:
                        return method(**args, player=player)
                    finally:
                        timing["search_ns"] = rpc_timing.perf_counter_ns() - started
                return method(**args, player=player)
            queue_order = len(self.queues[player])
            try:
                cfg = self.scenario.get("mvm", self.scenario)
                if cfg.get("allowed_commands") is not None and cmd not in cfg["allowed_commands"]:
                    raise GameError("command not allowed by scenario")
                self._validate_order(player, cmd, args)
                if sum(item[1] for item in self.queues[player]) >= self._order_cap():
                    raise GameError("order cap exceeded")
                if self.admission != "arrival" and player not in self._openings and hasattr(self.game, "_seat_opening"):
                    self._openings[player] = self.game._seat_opening(player)  # before this seat's first order of the slice
                value = self._run_order(player, queue_order, input_seq, method, args)
            except Exception as exc:
                self.log.write("submission", player=player, slice=self.slice, cmd=cmd, input_seq=input_seq, queue_order=queue_order, stage="submit", ok=False, error=str(exc))
                raise
            self.log.write("submission", player=player, slice=self.slice, cmd=cmd, input_seq=input_seq, queue_order=queue_order, stage="submit", ok=True, error=None)
            self.queues[player].append((cmd, 1, {"ok": True, "result": value, "cmd": cmd, "queue_order": queue_order, "input_seq": input_seq}))
            self._calls[player, queue_order] = (method, args)
            reply = {"queued": True, "queue_order": queue_order}
            if isinstance(value, dict) and value.get("converted_to_move"):
                reply.update(converted_to_move=True, conversion=value)
            return reply

    def reset(self, scenario=None, seed=None):
        with self.condition:
            if self.ready - ({2} if self.ai_seat else set()):
                raise GameError("cannot reset while a player is waiting")
            next_scenario = self.scenario
            if scenario is not None:
                if self.scenario_loader is None:
                    raise GameError("scenario changes are unavailable")
                next_scenario = self.scenario_loader(scenario)
            next_seed = self.seed
            if seed is not None:
                if type(seed) is not int or not 0 < seed < 2**31:
                    raise GameError("seed must be in 1..2^31-1")
                next_seed = seed
            if self.game_factory is None:
                raise GameError("warm reset is unavailable")
            capture, self.capture = getattr(self, "capture", None), None
            if capture is not None:
                try:
                    capture.retire()  # before the reload: an unread ground layer would be the next game's
                except Exception:
                    pass
            game = self.game_factory(self.game, next_scenario, next_seed)
            self.game, self.scenario, self.seed = game, next_scenario, next_seed
            self.log.close()
            if capture is not None:
                try:
                    capture.close()  # bounded join: replay_capture.JOIN_TIMEOUT
                except Exception:
                    pass
            self._initialize()
            return {"ok": True, "seed": self.seed}
