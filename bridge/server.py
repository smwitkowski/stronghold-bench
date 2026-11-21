"""bench-bridge: the only way into the game. Serves the SDK's REST API (/api/<cmd>),
an MCP server (/mcp) with the same commands, and /health on one port.

Every mutating command and every game event goes into an HMAC-chained log in
DATA_DIR, which the verifier reads after the agent container is stopped.
"""
import asyncio
import functools
import hashlib
import hmac
import json
import os
import random
import threading
import time
import uuid
from pathlib import Path

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from starlette.requests import Request
from starlette.responses import JSONResponse, StreamingResponse

from sim import Game, GameError

SCENARIO = os.environ["SCENARIO"]
SCENARIO_DIR = Path(os.environ.get("SCENARIO_DIR", Path(__file__).parent / "scenarios"))
DATA_DIR = Path(os.environ.get("DATA_DIR", "/var/lib/bench"))
KEY_FILE = Path(__file__).parent / "log.key"  # generated per image build (scripts/build-real-image.sh)
KEY = (os.environ.get("BENCH_LOG_KEY") or KEY_FILE.read_text().strip()).encode()
FINISH_TOKEN = hmac.new(KEY, b"finish", hashlib.sha256).hexdigest()


class Log:
    def __init__(self, path):
        self.f, self.prev, self.seq = open(path, "a"), "", 0
        self.events = []  # the game events written so far, as events() returns them

    def write(self, kind, **data):
        entry = {"seq": self.seq, "prev": self.prev, "kind": kind, **data}
        entry["mac"] = self.prev = hmac.new(KEY, json.dumps(entry, sort_keys=True).encode(), hashlib.sha256).hexdigest()
        self.f.write(json.dumps(entry, sort_keys=True) + "\n")
        self.f.flush()
        self.seq += 1
        if kind == "event":
            self.events.append({k: v for k, v in entry.items() if k not in ("prev", "mac", "kind")})


raw = (SCENARIO_DIR / f"{SCENARIO}.json").read_bytes()
scenario = json.loads(raw)
start_gold = scenario.get("mvm", {}).get("start_gold", 2000)
if type(start_gold) is not int or start_gold <= 0:
    raise ValueError("mvm.start_gold must be a positive integer")
MVM = bool(scenario.get("mvm"))
LEVEL = scenario.get("sdk_level", 1)  # SDK parity level: 2 adds G2's unit commands (registered only then)
ALLOWED = scenario.get("commands")  # the game-changing commands this task offers (None: all); reads and advance always work
seed = int(os.environ.get("SEED") or scenario.get("seed") or random.SystemRandom().randrange(2**31))
if scenario.get("backend") == "real":  # the actual game, under Wine in this container
    from real_game import Game
PARITY = scenario.get("parity")  # human-parity view (parity.py) and game-time costs per call (cost())
VIEW = bool(PARITY) and PARITY.get("view", True)  # "view": false keeps only the costs (an ablation)
if VIEW:
    from parity import ParityGame as Game
# A replay re-issues the logged charges as advances, so its bridge must not charge again (tools/real_smoke.py replay).
CHARGING = bool(PARITY) and not os.environ.get("BENCH_NO_CHARGE")
READS = {"state", "events", "look", "ascii_map", "find_sites", "report", "building_info"}  # looking; everything else but advance is clicking
game = Game(scenario, seed)
DATA_DIR.mkdir(parents=True, exist_ok=True)
log = Log(DATA_DIR / "log.jsonl")
BRIDGE_SHA = hashlib.sha256(b"".join(f.read_bytes() for f in sorted(Path(__file__).parent.glob("*.py")))).hexdigest()
log.write("start", scenario=SCENARIO, scenario_sha256=hashlib.sha256(raw).hexdigest(), seed=seed,
          run_id=uuid.uuid4().hex, bridge_sha256=BRIDGE_SHA,
          tick_budget=game.budget, gold=game.gold, **(game.pins() if hasattr(game, "pins") else {}))
lock = threading.Lock()
calls = open(DATA_DIR / "calls.jsonl", "a")  # unsigned: every API call, reads too, for studying agents (never scored)
calls_lock = threading.Lock()
REALTIME = bool(scenario.get("realtime"))
mcp = MCPServer("crusader", instructions="Stronghold Crusader. " + (
    "The game runs on its own at a fixed speed from your first call; advance(ticks) only waits." if REALTIME else
    "Game time moves only when you call advance(ticks)."))
API = {}
clock = {"thread": None}
cursor = [0]  # advance() returns the events from here on


def agent_events(evs):
    """The events as the agent sees them (parity: what a player would see); the signed log keeps them whole."""
    return evs if not VIEW else [v for v in map(Game.agent_event, evs) if v is not None]


def cost(cmd, kw):
    """Parity: the ticks a call costs. Looking costs read_cost, a command tick_cost, plus per_item for each extra
    thing it does (a find_sites candidate, a recruit, a lot of 5 traded), as each is one more click for a player."""
    try:
        n = {"find_sites": int(kw.get("limit", 5)), "recruit": int(kw.get("count", 1)),
             "trade": abs(int(kw.get("qty", 0))) // 5}.get(cmd, 0)
    except (TypeError, ValueError):
        n = 0
    return PARITY["read_cost" if cmd in READS else "tick_cost"] + PARITY.get("per_item", 0) * max(0, min(n, 100))


def charge(cmd, kw):
    """Parity: run a call's cost in game time before it answers (caller holds the lock), logged as an advance so the
    log replays."""
    if game.game_over or game.match_over or game.tick >= game.budget:
        return
    n = min(cost(cmd, kw), game.budget - game.tick)
    if n <= 0:  # a costless ablation
        return
    game.advance(n)
    log.write("command", tick=game.tick, cmd="advance", args={"ticks": n}, ok=True, charged=cmd)
    flush()


def flush():
    """Write the game's pending events to the signed log (caller holds the lock)."""
    for ev in game.events:
        log.write("event", **ev)
    game.events.clear()


def run_clock():
    while not game.finished and not game.match_over and not game.rt_stop and game.tick < game.budget:
        game.rt_step(lock, flush)


def start_clock():
    """Real time: the agent's first game call starts the clock (health checks do not)."""
    with lock:
        if clock["thread"] is None:
            game.rt_begin()
            flush()
            clock["thread"] = threading.Thread(target=run_clock, daemon=True)
            clock["thread"].start()


def command(mutates=True):
    def deco(fn):
        @functools.wraps(fn)
        def wrapped(**kw):
            t0, out, err = time.time(), None, None
            try:
                out = run(**kw)
                return out
            except Exception as e:
                err = str(e)
                raise
            finally:
                with calls_lock:
                    calls.write(json.dumps({"t": round(t0, 3), "ms": round(1000 * (time.time() - t0)), "cmd": fn.__name__,
                                            "args": kw, "tick": game.tick, "ok": err is None, "error": err and err[:300],
                                            "bytes": len(json.dumps(out, default=str))}, default=str) + "\n")
                    calls.flush()

        def run(**kw):
            if fn.__name__ == "advance":  # the events since the last advance (charged ticks too); events(since=) goes on
                out = run_cmd(**kw)
                with lock:
                    new = [e for e in log.events[-200:] if e["seq"] >= cursor[0]]
                    cursor[0] = log.seq
                return {**out, "events": agent_events(new), "next_since": cursor[0]}
            return run_cmd(**kw)

        def run_cmd(**kw):
            if MVM:
                raise ToolError("MCP is disabled in referee matches; use authenticated REST")
            if ALLOWED is not None and mutates and fn.__name__ not in (*ALLOWED, "advance", "look"):  # what the task docs offer
                raise ToolError(f"{fn.__name__} is not available in this task; available: {', '.join(ALLOWED)}")
            if REALTIME:
                start_clock()
                if fn.__name__ == "advance":  # waits for the clock, so it must not hold the lock the clock needs
                    try:
                        out, err = fn(**kw), None
                    except GameError as e:
                        out, err = None, str(e)
                    with lock:
                        if game.finished:  # the run ended while this call waited: the log is sealed
                            raise ToolError("the run is over")
                        log.write("command", tick=game.tick, cmd="advance", args=kw, ok=err is None, error=err)
                    if err:
                        raise ToolError(err)
                    return out
            with lock:
                if getattr(game, "finished", False):  # after the end entry the log is closed
                    raise ToolError("the run is over")
                try:
                    if CHARGING and fn.__name__ != "advance":
                        charge(fn.__name__, kw)
                    out = fn(**kw)
                except GameError as e:
                    if mutates:
                        log.write("command", tick=game.tick, cmd=fn.__name__, args=kw, ok=False, error=str(e))
                    raise ToolError(str(e)) from None  # MCP shows ToolError text to the model
                if mutates:
                    log.write("command", tick=game.tick, cmd=fn.__name__, args=kw, ok=True)
                    for ev in game.events:
                        log.write("event", **ev)
                    game.events.clear()
                    (DATA_DIR / "state.json").write_text(json.dumps(game.state()))
                return out
        API[fn.__name__] = wrapped
        mcp.tool()(wrapped)
        return wrapped
    return deco


@command(mutates=False)
def state() -> dict:
    """Full game state: gold, popularity, population, stock, buildings, units, tick."""
    return game.state()


@command(mutates=False)
def ascii_map(x0: int = 0, y0: int = 0, x1: int = 399, y1: int = 399) -> str:
    """Tile map, one character per tile, row 0 at the top; optionally only tiles x0..x1, y0..y1. Legend in /bench/docs."""
    rows = game.ascii_map().split("\n")
    return "\n".join(r[max(0, x0):x1 + 1] for r in rows[max(0, y0):y1 + 1])


@command(mutates=False)
def find_sites(building: str, limit: int = 5, near_x: int | None = None, near_y: int | None = None) -> list:
    """Top-left positions where the game itself would place this building now, nearest to (near_x, near_y) or the keep
    first, none overlapping each other or a build you queued."""
    near = (near_x, near_y) if near_x is not None and near_y is not None else None
    return game.find_sites(building, limit, near)


@command(mutates=False)
def events(since: int = 0) -> list:
    """Game events (month_end, build_refused, ...) whose seq >= since. seq numbers the bridge's log, not ticks;
    advance() returns the events it crossed and next_since, the value to pass next time."""
    return agent_events([e for e in log.events if e["seq"] >= since])


@command()
def build(building: str, x: int, y: int) -> dict:
    """Place a building with its top-left corner at (x, y)."""
    return game.build(building, x, y)


@command()
def demolish(building_id: int) -> dict:
    """Remove a building. No refund."""
    return game.demolish(building_id)


@command()
def set_tax(level: int) -> dict:
    """Tax level -3 (big bribe) .. 8 (cruel)."""
    return game.set_tax(level)


@command()
def set_rations(level: str) -> dict:
    """none, half, normal, extra, or double."""
    return game.set_rations(level)


@command()
def trade(good: str, qty: int) -> dict:
    """Buy (qty > 0) or sell (qty < 0) at your market, in multiples of 5. Needs a market building.
    In referee matches, buying food requires an existing granary; one queued this turn counts next turn."""
    return game.trade(good, qty)


@command()
def recruit(unit: str, count: int = 1) -> dict:
    """Recruit soldiers at your barracks for gold, one weapon (and armour) each and an idle peasant each, or Arabian
    mercenaries at your mercenary post for gold and an idle peasant each."""
    return game.recruit(unit, count)


if LEVEL >= 2:
    @command()
    def move(unit_ids: list[int] | None, x: int, y: int, waypoints: list[list[int]] | None = None) -> dict:
        """Send these of your soldiers (ids from state()['units']) to tile (x, y) as one group; with waypoints
        ([[x, y], ...], up to 8) they go on to each in order, as Shift+clicks do."""
        return game.move(unit_ids, x, y, waypoints)
else:
    @command()
    def move(unit_ids: list[int] | None, x: int, y: int) -> dict:
        """Send these of your soldiers (ids from state()['units']) to tile (x, y) as one group."""
        return game.move(unit_ids, x, y)


@command()
def attack(unit_ids: list[int] | None, target_id: int) -> dict:
    """Order these of your soldiers to attack one enemy soldier (its id from state()['units'])."""
    return game.attack(unit_ids, target_id)


@command()
def attack_building(unit_ids: list[int] | None, building_id: int) -> dict:
    """Order these of your soldiers to attack one enemy building (its id from state()['enemy']['buildings'])."""
    return game.attack(unit_ids, building_id=building_id)


@command()
def build_wall(x1: int, y1: int, x2: int, y2: int, kind: str = "wall") -> dict:
    """Build a straight horizontal or vertical line of stone wall (kind "wall") or of stairs leading up onto one of your
    walls (kind "stairs", starting next to the wall) from (x1, y1) to (x2, y2). Half a stone per tile."""
    return game.build_wall(x1, y1, x2, y2, kind)


if LEVEL >= 2:  # G2: the unit panel's buttons and orders (docs/re-findings-units.md)
    @command()
    def set_stance(unit_ids: list[int] | None, stance: str) -> dict:
        """Set these of your soldiers' stance: stand_ground, defensive or aggressive."""
        return game.set_stance(unit_ids, stance)

    @command()
    def stop(unit_ids: list[int] | None) -> dict:
        """Stop these of your soldiers where they are."""
        return game.stop(unit_ids)

    @command()
    def disband(unit_ids: list[int] | None) -> dict:
        """Send these of your soldiers back to the campfire as peasants (nothing is refunded)."""
        return game.disband(unit_ids)

    @command()
    def patrol(unit_ids: list[int] | None, points: list[list[int]]) -> dict:
        """Make these of your soldiers patrol the markers [[x, y], ...] (1 to 9) in order, over and over."""
        return game.patrol(unit_ids, points)

    @command()
    def attack_ground(unit_ids: list[int] | None, x: int, y: int) -> dict:
        """Order these of your ranged soldiers to shoot at whatever comes near tile (x, y)."""
        return game.attack_ground(unit_ids, x, y)

    @command()
    def attack_wall(unit_ids: list[int] | None, x: int, y: int) -> dict:
        """Order these of your soldiers to attack the enemy wall at tile (x, y)."""
        return game.attack_wall(unit_ids, x, y)


if LEVEL >= 3:  # G3a: siege engines (docs/re-findings-siege.md)
    @command()
    def build_siege(engineer_ids: list[int] | None, engine: str, x: int, y: int) -> dict:
        """Have these of your engineers build a siege engine (catapult, trebuchet, battering_ram, siege_tower,
        portable_shield or fire_ballista) from a tent with its
        top-left corner at (x, y). The game takes the engine's gold; the engineers build it, then crew it."""
        return game.build_siege(engineer_ids, engine, x, y)

    @command()
    def man(engineer_ids: list[int] | None, engine_id: int) -> dict:
        """Send these of your engineers to crew one of your siege engines that is short of crew."""
        return game.man(engineer_ids, engine_id)

    @command()
    def unman(engine_id: int) -> dict:
        """Take the crew off one of your siege engines (it then takes no orders until manned again)."""
        return game.unman(engine_id)

    @command()
    def buy_ammo(engine_id: int) -> dict:
        """Buy 20 shots for one of your catapults or trebuchets for 10 stone."""
        return game.buy_ammo(engine_id)

    @command()
    def throw_cow(engine_id: int, x: int, y: int) -> dict:
        """Have one of your catapults or trebuchets throw one of your cows (from a dairy farm) at tile (x, y)."""
        return game.throw_cow(engine_id, x, y)

    @command()
    def set_ladder(unit_ids: list[int] | None, x: int, y: int) -> dict:
        """Have these of your laddermen raise a ladder against the enemy wall at tile (x, y)."""
        return game.set_ladder(unit_ids, x, y)

    @command()
    def dig_tunnel(unit_ids: list[int] | None, x: int, y: int) -> dict:
        """Have these of your tunnelers dig a tunnel from an entrance with its top-left corner at (x, y) towards the enemy."""
        return game.dig_tunnel(unit_ids, x, y)


if LEVEL >= 4:  # G4: economy and upkeep (docs/re-findings-economy.md)
    @command()
    def repair(building_id: int) -> dict:
        """Repair one of your damaged buildings for the game's price in wood and stone (refused while the enemy is near)."""
        return game.repair(building_id)

    @command()
    def set_building_active(building_id: int, active: bool) -> dict:
        """Wake (true) or put to sleep (false) this building's type: the game does it for every building of yours of that type."""
        return game.set_building_active(building_id, active)

    @command()
    def set_workshop_product(building_id: int, weapon: str) -> dict:
        """Choose what one of your workshops makes: fletcher bows|crossbows, poleturner spears|pikes, blacksmith maces|swords."""
        return game.set_workshop_product(building_id, weapon)

    @command()
    def set_food_allowed(food: str, allowed: bool) -> dict:
        """Let your people eat (true) or stop them eating (false) one food from the granary: apples, cheese, meat or bread."""
        return game.set_food_allowed(food, allowed)


if LEVEL >= 5:  # G5: castle defences (docs/re-findings-defences.md)
    @command()
    def set_gate(building_id: int, open: bool) -> dict:
        """Open (true) or close (false) one of your gatehouses or drawbridges; a closed gate stops every unit, yours too."""
        return game.set_gate(building_id, open)

    @command()
    def plan_moat(x1: int, y1: int, x2: int, y2: int, dig: bool = True) -> dict:
        """Mark a straight line of moat to dig (dig=false removes the plan there); diggers then dig it (dig_moat)."""
        return game.plan_moat(x1, y1, x2, y2, dig)

    @command()
    def dig_moat(unit_ids: list[int] | None, x: int, y: int) -> dict:
        """Have these diggers (archers, spearmen, pikemen, macemen, engineers, slaves) dig your moat plan from tile (x, y)."""
        return game.dig_moat(unit_ids, x, y)

    @command()
    def fill_moat(unit_ids: list[int] | None, x: int, y: int) -> dict:
        """Have these units fill in the enemy moat at tile (x, y)."""
        return game.fill_moat(unit_ids, x, y)

    @command()
    def delete_wall(x: int, y: int) -> dict:
        """Remove one of your wall tiles (the castle menu's Delete tool); half its stone comes back."""
        return game.delete_wall(x, y)

    @command()
    def light_pitch(unit_ids: list[int] | None, x: int, y: int) -> dict:
        """Have these archers light their arrows at your brazier on tile (x, y); burning arrows set pitch ditches alight."""
        return game.light_pitch(unit_ids, x, y)

    @command()
    def oil_duty(engineer_ids: list[int] | None, smelter_id: int) -> dict:
        """Put these engineers to work at your oil smelter; they fetch pots of boiling oil from it."""
        return game.oil_duty(engineer_ids, smelter_id)

    @command()
    def pour_oil(engineer_ids: list[int] | None, x: int, y: int) -> dict:
        """Have these engineers, carrying oil, pour it at tile (x, y)."""
        return game.pour_oil(engineer_ids, x, y)


if LEVEL >= 6:  # G6: allies (docs/re-findings-allies.md)
    @command()
    def ally_order(ally: int, order: str, target: int | None = None) -> dict:
        """Ask your ally (a player in state()['allies']['players']) to 'attack' an enemy player (target), 'defend' your
        castle, or 'cancel' his orders. He may refuse; state()['allies']['panel'] shows his order once he agreed."""
        return game.ally_order(ally, order, target)

    @command()
    def ally_send_goods(ally: int, good: str, qty: int) -> dict:
        """Give your ally qty (a multiple of 5) of one of your goods or gold; he gets as much as his stores can take."""
        return game.ally_send_goods(ally, good, qty)

    @command()
    def ally_request_goods(ally: int, good: str, qty: int) -> dict:
        """Ask your ally for qty (a multiple of 5) of a good; refused at once if he will not give it or you have no room."""
        return game.ally_request_goods(ally, good, qty)

if LEVEL >= 6 or (LEVEL >= 5 and MVM and scenario["mvm"].get("siege_economy")):
    @command()
    def report(page: str) -> dict:
        """The numbers one of the scribe's pages shows: popularity (each factor and the coming month's change, in
        popularity points), fear, religion, army, food, population, stores, weapons; or merit (the Order of Merit)."""
        return game.report(page)

    @command()
    def building_info(building_id: int) -> dict:
        """What one of your buildings' panel shows when you select it (its numbers and status lines)."""
        return game.building_info(building_id)


if LEVEL >= 6:
    @command()
    def ally_answer(ally: int, accept: bool) -> dict:
        """Answer the goods request your ally made (state()['allies']['panel']): accept sends them, false refuses."""
        return game.ally_answer(ally, accept)


if VIEW:  # logged like commands (they change what later commands may do), so a replay repeats them
    @command()
    def look(x: int, y: int) -> dict:
        """Move the camera so tile (x, y) is in the middle of the screen. Returns the view: its centre and, per map row y
        in view, the first and last tile x ([y, x0, x1])."""
        return game.look(x, y)

    @command()
    def select(unit_ids: list[int]) -> dict:
        """Select these of your soldiers on screen; the selection stays while the camera moves, and move/attack with
        unit_ids null order it."""
        return game.select(unit_ids)


def advance(ticks: int) -> dict:
    return game.rt_wait(ticks) if REALTIME else game.advance(ticks)


advance.__doc__ = ("Wait until the game clock, which runs on its own, has moved this many ticks (1..3000). It does not "
                   "move time." if REALTIME else "Run the game for this many ticks (1..3000). The only way time moves.") + \
    " Returns the tick, ticks_left, the events of those ticks and next_since for events(since=)."
command()(advance)



def match_order_cap(ticks):
    """Maximum orders for a requested slice length."""
    return max(2, (12 * ticks + 199) // 200)


def match_own_half(keeps, player, x, y):
    home, enemy = keeps[player], keeps[3 - player]
    return ((x - home[0]) ** 2 + (y - home[1]) ** 2 <=
            (x - enemy[0]) ** 2 + (y - enemy[1]) ** 2)


class MatchReferee:
    """Lockstep referee. Unsupported operations fail closed."""
    def __init__(self):
        import real_game as real
        import inspect
        self.inspect = inspect
        self.condition = threading.Condition(lock)
        self.timeout = float(os.environ.get("BENCH_TURN_TIMEOUT", scenario["mvm"].get("turn_timeout", 180)))
        if self.timeout <= 0:
            raise ValueError("turn timeout must be positive")
        self.tokens = {p: os.environ.get(f"BENCH_P{p}_TOKEN") or hmac.new(KEY, f"mvm-player-{p}".encode(), hashlib.sha256).hexdigest() for p in (1, 2)}
        if hmac.compare_digest(self.tokens[1], self.tokens[2]):
            raise ValueError("player tokens must differ")
        self.slice = 0
        self.queues = {1: [], 2: []}
        self.ai_seat = scenario["mvm"].get("ai_seat")
        self.peace = scenario["mvm"].get("peace_ticks", 0)
        if type(self.peace) is not int or self.peace < 0:
            raise ValueError("peace_ticks must be a non-negative integer")
        if self.ai_seat is not None and (type(self.ai_seat) is not int or self.ai_seat != 2):
            raise ValueError("ai_seat must be 2")
        self.ready = {self.ai_seat} if self.ai_seat else set()
        self.hints = {1: 200, 2: 200}
        self.timeouts = {1: 0, 2: 0}
        self.results = {}
        self.over = None
        from mvm_view import Camera
        terrain = real.Terrain(game.pid)
        keeps = {b["owner"]: (b["x"], b["y"]) for b in real.buildings(game.pid, terrain, game.bt_names)
                 if b["type"] == "keep" and b["owner"] in (1, 2)}
        if set(keeps) != {1, 2}:
            raise RuntimeError("referee requires a keep for each player")
        self.keeps = keeps
        self.lord_uids = {p: real.i32(game.pid, real.LORD_UID + real.STRIDE * (p - 1)) for p in (1, 2)}
        live = real.units(game.pid)
        if not all(real.lord_alive(game.pid, self.lord_uids[p], live=live, player=p) for p in (1, 2)):
            raise RuntimeError("referee requires both original lords alive at start")
        if scenario["mvm"].get("cap_rule") == "lord_health":
            self.lord_start_health = {
                p: next(u["hp"] for u in live if u["uid"] == self.lord_uids[p] and u["owner"] == p)
                for p in (1, 2)
            }
        self.cameras = {p: Camera.from_game(game, keeps[p]) for p in (1, 2)}
        self.full_hp = {1: {}, 2: {}}
        self.selections = {1: [], 2: []}
        if self.ai_seat is None:
            real.ui_write(0x0191DE7C + 8, 0, pid=game.pid)
            real.ui_write(0x0115BDF8 + 2 * real.STRIDE + 0x2300, 0, pid=game.pid)
            real.ui_write(0x0191DE10 + 8, 2, pid=game.pid)
        from mvm_setup import set_starting_gold
        gold_before, gold_after = set_starting_gold(game, real, start_gold)
        extra = {}
        if scenario["mvm"].get("equal_start"):
            if self.ai_seat is not None:
                raise ValueError("equal_start needs both seats controlled by players")
            from mvm_setup import equalize_start
            extra["equal_start"] = equalize_start(game, real, keeps)
        # The game constructor snapshots before referee setup; both seats need the
        # same pause-start resources after starting gold and equalization are applied.
        game._snapshot_stock()
        if self.ai_seat is None:
            log.write("mvm_start", tick=game.tick, ai_off=2, gold_before=gold_before, gold_after=gold_after,
                      input_history_complete=True, **extra)
        else:
            log.write("mvm_start", tick=game.tick, ai_seat=self.ai_seat, gold_before=gold_before, gold_after=gold_after,
                      input_history_complete=True)
        self.opened = time.monotonic()
        threading.Thread(target=self._watch_timeout, daemon=True).start()

    def player(self, request):
        auth = request.headers.get("authorization", "")
        token = auth[7:] if auth.startswith("Bearer ") else ""
        return next((p for p, t in self.tokens.items() if token and hmac.compare_digest(token.encode(), t.encode())), None)

    def _watch_timeout(self):
        while True:
            with self.condition:
                if self.over:
                    return
                remaining = self.opened + self.timeout - time.monotonic()
                if remaining > 0:
                    self.condition.wait(remaining)
                    continue
                self._expire_turn()

    def _expire_turn(self):
        """Apply one deadline atomically to both players; caller holds the condition."""
        expired = []
        for p in (1, 2):
            if p not in self.ready:
                self.queues[p] = []
                self.timeouts[p] += 1
                self.ready.add(p)
                log.write("timeout", player=p, slice=self.slice, tick=game.tick, timeouts=dict(self.timeouts))
                if self.timeouts[p] >= 3:
                    expired.append(p)
        if expired:
            self.over = ({"reason": "simultaneous timeout", "result": "void"} if len(expired) == 2
                         else {"forfeit": expired[0]})
            self.condition.notify_all()
        else:
            self._resolve()

    def _observation(self, player):
        import real_game as real
        terrain = real.Terrain(game.pid)
        live = real.units(game.pid)
        buildings = real.buildings(game.pid, terrain, game.bt_names)
        own = {(u["id"], u["uid"]): u for u in live
               if u["owner"] == player and u["type"] in real.UNIT_NAMES}
        own_buildings = {(b["id"], b["uid"]): b for b in buildings if b["owner"] == player}
        enemies = {(u["id"], u["uid"]): u for u in live
                   if u["owner"] == 3 - player and u["hp"] > 0 and u["type"] in real.UNIT_NAMES}
        threats = {key: u for key, u in enemies.items()
                   if match_own_half(self.keeps, player, u["x"], u["y"])
                   and any((u["x"] - b["x"]) ** 2 + (u["y"] - b["y"]) ** 2 <= 20 ** 2
                           for b in own_buildings.values())}
        stock = real.read_state(game.pid, player=player)["stock"]
        lord = real.lord(game.pid, player=player)
        return {"units": own, "buildings": own_buildings, "threats": threats, "enemies": enemies,
                "lord": lord, "food": sum(stock[f] for f in real.FOODS),
                "engines": {(u["id"], u["uid"]) for u in live
                            if u["owner"] == player and u["hp"] > 0 and u["type"] in real.ENGINE_NAMES}}

    @staticmethod
    def _alerts(previous, now):
        alerts = []
        for key in now["threats"].keys() - previous["threats"].keys():
            unit = now["threats"][key]
            old = previous["enemies"].get(key)
            if old and (old["x"], old["y"]) != (unit["x"], unit["y"]):
                alerts.append(f"Enemy soldier entered territory: id {unit['id']} type {unit['type']}")
        old_lord, lord = previous["lord"], now["lord"]
        if old_lord and (not lord or lord["hp"] < old_lord["hp"]):
            alerts.append("Own lord damaged")
        for key, unit in previous["units"].items():
            if key in now["units"] and now["units"][key]["hp"] < unit["hp"]:
                alerts.append(f"Own soldier damaged: id {unit['id']} type {unit['type']}")
        for key, building in previous["buildings"].items():
            if key not in now["buildings"]:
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

    def _validate_build_half(self, player, cmd, args):
        import real_game as real
        if cmd == "build":
            if args["building"] in real.MOUNTS:
                if not scenario["mvm"].get("siege_economy"):
                    raise ToolError(f"{args['building']} is not available in referee matches yet (refused for both seats)")
                size = 1  # the clicked tower-top tile; Game.build also checks ownership
            elif args["building"] in game.decorations:  # braziers, flags and heads go on one wall or tower-top tile
                size = 1
            else:
                try:
                    size = real.footprint(args["building"])[1]
                except KeyError:
                    raise ToolError("building footprint is unavailable in referee mode") from None
            x, y = args["x"], args["y"]
            points = ((x, y), (x + size - 1, y), (x, y + size - 1),
                      (x + size - 1, y + size - 1))
        elif cmd in ("build_wall", "plan_moat"):  # a straight line: both ends in the half keep every tile in it
            points = ((args["x1"], args["y1"]), (args["x2"], args["y2"]))
        elif cmd == "dig_moat":
            points = ((args["x"], args["y"]),)
        elif cmd in ("build_siege", "dig_tunnel"):
            name = args["engine"] if cmd == "build_siege" else "tunnel"
            try:
                size = real.footprint(name)[1]
            except KeyError:
                raise ToolError("building footprint is unavailable in referee mode") from None
            x, y = args["x"], args["y"]
            points = ((x, y), (x + size - 1, y), (x, y + size - 1),
                      (x + size - 1, y + size - 1))
        else:
            return
        if not all(match_own_half(self.keeps, player, x, y) for x, y in points):
            raise ToolError("building footprint must be entirely in your own half" if cmd == "build" else
                            f"{cmd} must stay entirely in your own half")

    SIEGE_ECONOMY_COMMANDS = frozenset({
        "build_siege", "man", "unman", "buy_ammo", "throw_cow", "set_ladder", "dig_tunnel",
        "set_workshop_product", "set_building_active", "set_food_allowed", "building_info", "report",
    })

    PEACE_REFUSED = ("attack", "attack_building", "attack_ground", "attack_wall", "dig_tunnel", "throw_cow", "set_ladder",
                     "fill_moat")

    def _validate_peace(self, player, cmd, args):
        """mvm.peace_ticks (no-rush rule): until that match tick no order may reach the enemy. Attacks of any kind
        are refused, and moves and patrols must stay in the player's own half (the build-half rule)."""
        if game.tick >= self.peace:
            return
        if cmd in self.PEACE_REFUSED:
            raise ToolError(f"peace time: no attacks before tick {self.peace} ({self.peace - game.tick} ticks left)")
        points = []
        if cmd == "move":
            points = [(args.get("x"), args.get("y"))] + [tuple(p) for p in (args.get("waypoints") or [])]
        elif cmd == "patrol":
            points = [tuple(p) for p in (args.get("points") or [])]
        if any(not match_own_half(self.keeps, player, x, y) for x, y in points):
            raise ToolError(f"peace time: until tick {self.peace} soldiers may only move inside your own half")

    def _validate_target(self, player, cmd, args, visible=None):
        if cmd not in ("attack", "attack_building"):
            return
        if visible is None:
            from mvm_view import game_state
            visible = game_state(game, player, self.cameras[player], self.full_hp[player])
        target, building = args.get("target_id"), args.get("building_id")
        if (target is None) == (building is None):
            raise ToolError("give exactly one of target_id or building_id")
        if target is not None:
            allowed = {u["id"] for u in visible.get("units", []) if u.get("owner") not in (0, player)}
            if type(target) is not int or target not in allowed:
                raise ToolError("target is not a visible enemy unit")
        else:
            allowed = {b["id"] for b in visible.get("enemy", {}).get("buildings", []) if b.get("owner") not in (0, player)}
            if type(building) is not int or building not in allowed:
                raise ToolError("target is not a visible enemy building")

    def _match_result(self):
        import real_game as real
        from mvm_result_engine import decide
        live = real.units(game.pid)
        alive = {p: real.lord_alive(game.pid, self.lord_uids[p], live=live, player=p) for p in (1, 2)}
        draw_at_cap = scenario["mvm"].get("draw_at_cap", False)
        cap_rule = scenario["mvm"].get("cap_rule")
        at_cap = all(alive.values()) and game.tick >= game.budget
        scores = ({p: real.skirmish_score(game.pid, player=p)["score"] for p in (1, 2)}
                  if cap_rule is None and not draw_at_cap and at_cap else None)
        health = ({p: next(u["hp"] for u in live if u["uid"] == self.lord_uids[p] and u["owner"] == p)
                   for p in (1, 2)} if cap_rule == "lord_health" and at_cap else None)
        return decide(alive, game.tick, game.budget, scores, draw_at_cap=draw_at_cap,
                      cap_rule=cap_rule, health=health,
                      full_health=self.lord_start_health if cap_rule == "lord_health" else None)

    def _resolve(self):
        current = self.slice
        first = 1 + ((seed + current) % 2)
        results = {1: [], 2: []}
        command_records = []
        game._mvm_pending_orders = {}
        game._mvm_trade_pending = []
        if any(cmd == "trade" for p in (1, 2) for cmd, _, _ in self.queues[p]):
            import real_game as real
            game._mvm_trade_before = real.trade_counters(game.pid)
        requested = min(*self.hints.values(), max(0, game.budget - game.tick))
        cap = match_order_cap(requested)
        try:
            # Capture target visibility before either player's orders are dispatched.
            from mvm_view import game_state
            targets = {p: game_state(game, p, self.cameras[p], self.full_hp[p])
                       for p in (1, 2) if any(cmd in ("attack", "attack_building")
                                                for cmd, _, _ in self.queues[p])}
            for p in (first, 3 - first):
                used = 0
                for queue_order, (cmd, args, count) in enumerate(self.queues[p]):
                    used += count
                    try:
                        if used > cap:
                            raise ToolError(f"order cap exceeded ({cap} for {requested} ticks)")
                        self._validate_build_half(p, cmd, args)
                        self._validate_peace(p, cmd, args)
                        self._validate_target(p, cmd, args, targets.get(p))
                        method = game.attack if cmd == "attack_building" else getattr(game, cmd)
                        pending_count = len(getattr(game, "_pending", ()))
                        wall_count = len(getattr(game, "_pending_walls", ()))
                        trade_count = len(game._mvm_trade_pending)
                        value = method(**args, player=p)
                        for entry in game._mvm_trade_pending[trade_count:]:
                            entry["order"] = queue_order
                        result = {"ok": True, "result": value}
                        if cmd in ("build", "build_wall"):
                            for entry in (list(getattr(game, "_pending", ())[pending_count:]) +
                                          list(getattr(game, "_pending_walls", ())[wall_count:])):
                                game._mvm_pending_orders[id(entry)] = queue_order
                    except Exception as exc:
                        result = {"ok": False, "error": str(exc)}
                    results[p].append(result)
                    command_records.append(dict(player=p, slice=current, tick=game.tick, cmd=cmd, args=args,
                                                result=result, queue_order=queue_order))
            before = game.tick
            alert_cursor = len(log.events)
            requested = min(*self.hints.values(), game.budget - before)
            if requested <= 0:
                self.over = self._match_result()
                ran = 0
            else:
                observations = {p: self._observation(p) for p in (1, 2)}
                alerts = {1: None, 2: None}
                def observe():
                    for p in (1, 2):
                        now = self._observation(p)
                        for text in self._alerts(observations[p], now):
                            if alerts[p] is None:
                                alerts[p] = text
                            log.write("event", type="match_alert", tick=game.tick, player=p, text=text)
                        observations[p] = now
                    self.over = self._match_result()
                    return bool(self.over) or (game.tick - before >= 25 and any(alerts.values()))

                game.flush_deferred_effects()
                game.advance_observed(requested, observe)
                ran = game.tick - before
                self.over = self._match_result()
                if not self.over and (game.game_over or game.match_over or ran < requested and not any(alerts.values())):
                    import real_game as real
                    live = real.units(game.pid)
                    lords = {p: next(({k: u[k] for k in ("id", "uid", "hp")} for u in live
                                      if u["id"] == real.i32(game.pid, real.LORD_ID + real.STRIDE * (p - 1))), None)
                             for p in (1, 2)}
                    self.over = {"error": "game halted before a referee-decided outcome",
                                 "why": {"game_over": game.game_over, "match_over": game.match_over, "ran": ran,
                                         "requested": requested, "gameOver_flag": real.i32(game.pid, real.GAME_OVER),
                                         "winners": [real.i32(game.pid, real.WINNERS + 2 * p) & 0xFFFF for p in (1, 2)],
                                         "lord_uids": self.lord_uids, "lords": lords}}
            pending_events = list(game.events)
            for event in pending_events:
                order = event.pop("_order", None)
                player = event.get("player")
                if event.get("type") not in ("build_refused", "trade_refused", "trade_verified") or order is None or player not in results:
                    continue
                result = results[player][order]
                if event["type"] == "trade_verified":
                    result["result"]["sold"] = event["sold_qty"]
                    continue
                result["ok"] = False
                if event["type"] == "trade_refused":
                    result["error"] = event["reason"]
                    result["completed"] = event["completed"]
                    result["lots"] = event["lots"]
                    if "sold_qty" in event:
                        result["sold_qty"] = event["sold_qty"]
                    continue
                result["error"] = "the game did not place it"
                if event.get("reason") and event["reason"] != "the spot was not free when time moved":
                    result["error"] += ": " + event["reason"]
                for key in ("built", "tiles"):
                    if key in event:
                        result[key] = event[key]
            pending_events = [event for event in pending_events if event.get("type") != "trade_verified"]
            game.events[:] = [event for event in game.events if event.get("type") != "trade_verified"]
            for record in command_records:
                log.write("command", **record)
            flush()
            from mvm_view import redact_event
            for p in (1, 2):
                if p == self.ai_seat:
                    continue
                own_events = [safe for e in pending_events if (safe := redact_event(e, p)) is not None]
                own_events.extend({k: e[k] for k in ("seq", "type", "tick", "player", "text")}
                                  for e in log.events[alert_cursor:] if e.get("type") == "match_alert" and e.get("player") == p)
                self.results[(current, p)] = {"slice": current, "ticks_run": ran, "early_stop": ran < requested and not self.over,
                                               "alert": alerts.get(p) if requested > 0 else None, "results": results[p], "events": own_events, "match_over": self.over}
            import real_game as real
            snapshot = sorted((u["id"], u["type"], u["owner"], u["uid"], u["x"], u["y"], u["hp"])
                              for u in real.units(game.pid))
            stocks = [[real.i32(game.pid, real.STOCK + (p - 1) * real.STRIDE + 4 * i)
                       for i in range(25)] for p in (1, 2)]
            fingerprint = hashlib.sha256(repr((real.i32(game.pid, real.TICK), snapshot, *stocks)).encode()).hexdigest()[:16]
            log.write("slice", slice=current, tick=game.tick, ticks_run=ran, first_player=first,
                      fingerprint=fingerprint, match_over=self.over, timeouts=dict(self.timeouts))
        except Exception as exc:
            self.over = {"error": str(exc)}
        self.slice += 1
        self.queues = {1: [], 2: []}
        self.ready = {self.ai_seat} if self.ai_seat else set()
        self.hints = {1: 200, 2: 200}
        self.opened = time.monotonic()
        self.condition.notify_all()

    def call(self, player, cmd, args):
        with self.condition:
            if player == self.ai_seat:
                raise ToolError("seat 2 is controlled by the built-in AI")
            if not self.over and time.monotonic() >= self.opened + self.timeout:
                self._expire_turn()
                raise ToolError("turn deadline expired; retry in the next slice" if not self.over
                                else f"match over: {self.over}")
            if self.over:
                raise ToolError(f"match over: {self.over}")
            if cmd == "advance":
                raise ToolError("advance is unavailable in referee matches; use end_turn")
            if cmd == "end_turn":
                if set(args) - {"max_ticks"}:
                    raise ToolError("end_turn accepts only max_ticks")
                hint = args.get("max_ticks", 200)
                if type(hint) is not int or not 1 <= hint <= 200:
                    raise ToolError("max_ticks must be an integer from 1 to 200")
                self.hints[player] = hint
                if player in self.ready:
                    raise ToolError("turn already ended")
                current = self.slice
                self.ready.add(player)
                self.timeouts[player] = 0
                log.write("input", player=player, slice=current, cmd="end_turn", args={"max_ticks": hint})
                log.write("end_turn", player=player, slice=current, tick=game.tick, max_ticks=hint,
                          think_time=time.monotonic() - self.opened)
                if len(self.ready) == 2:
                    self._resolve()
                else:
                    while self.slice == current and not self.over:
                        self.condition.wait()
                if (current, player) not in self.results:
                    raise ToolError(f"match over: {self.over}")
                return self.results.pop((current, player))
            if player in self.ready:
                raise ToolError("turn already ended")
            if "player" in args or "tribe" in args or "tribe_id" in args:
                raise ToolError("player and tribe identifiers cannot be supplied")
            if cmd == "look":
                from mvm_view import game_look
                try:
                    self.inspect.signature(self.cameras[player].look).bind(**args)
                    view = game_look(game, self.cameras[player], args["x"], args["y"], self.full_hp[player])
                    log.write("input", player=player, slice=self.slice, cmd="look", args=args)
                    return view
                except (TypeError, GameError) as exc:
                    raise ToolError(str(exc)) from None
            if cmd == "events":
                from mvm_view import redact_event
                if set(args) - {"since"} or type(args.get("since", 0)) is not int:
                    raise ToolError("events accepts an integer since")
                return [safe for event in log.events if event["seq"] >= args.get("since", 0)
                        if (safe := ({k: event[k] for k in ("seq", "type", "tick", "player", "text")}
                                     if event.get("type") == "match_alert" and event.get("player") == player
                                     else redact_event(event, player))) is not None]
            if cmd == "ascii_map":
                from mvm_view import game_map
                if set(args) - {"x0", "y0", "x1", "y1"} or any(type(v) is not int for v in args.values()):
                    raise ToolError("ascii_map bounds must be integers")
                x0, y0 = max(0, args.get("x0", 0)), max(0, args.get("y0", 0))
                x1, y1 = args.get("x1", 399), args.get("y1", 399)
                rows = game_map(game, player).splitlines()
                return "\n".join(row[x0:x1 + 1] for row in rows[y0:y1 + 1])
            if cmd == "select":
                if set(args) != {"unit_ids"} or not isinstance(args["unit_ids"], list):
                    raise ToolError("select requires a list of own unit_ids")
                ids = args["unit_ids"]
                owned = {u["id"] for u in game.state(player=player).get("units", []) if u.get("owner") == player}
                if any(type(uid) is not int or uid not in owned for uid in ids):
                    raise ToolError("selection contains a unit not owned by this player")
                self.selections[player] = list(ids)
                log.write("input", player=player, slice=self.slice, cmd="select", args=args)
                return {"selected": list(ids)}
            if cmd == "mvm_diagnostics":
                if os.environ.get("BENCH_MVM_DIAGNOSTICS") != "1":
                    raise ToolError("diagnostics disabled")
                import real_game as real
                if args == {"action": "units"}:
                    return {"units": real.units(game.pid)}
                if set(args) == {"action", "inside", "outside"} and args["action"] in ("ring", "path"):
                    for point in (args["inside"], args["outside"]):
                        if (not isinstance(point, dict) or set(point) != {"x", "y"}
                                or any(type(point[k]) is not int for k in ("x", "y"))):
                            raise ToolError("ring samples must be x, y integer coordinates")
                    is_ring = args["action"] == "ring"
                    reachable = game.path_reachable(3 - player if is_ring else player, args["inside"], args["outside"])
                    return {"ring_closed": not reachable} if is_ring else {"reachable": reachable}
                if set(args) != {"action", "building"} or args["action"] != "placement":
                    raise ToolError("invalid diagnostics request")
                home, enemy = self.keeps[player], self.keeps[3 - player]
                region = {}
                for row in range(real.MAP_SIDE):
                    xs = [col for col in range(real.MAP_SIDE)
                          if (col-home[0])**2 + (row-home[1])**2 <= (col-enemy[0])**2 + (row-enemy[1])**2]
                    if xs:
                        region[row] = (xs[0], xs[-1])
                diagnostic = {}
                sites = game.find_sites(args["building"], 5, home, player=player,
                                        region=region, diagnostics=diagnostic, probe_limit=None)
                return {"home": home, "enemy": enemy, "half": "tiles no farther from home than enemy",
                        "diagnostics": diagnostic, "sites": sites}
            if cmd == "commands":
                if args:
                    raise ToolError("commands accepts no arguments")
                from mvm_commands import catalog
                return catalog(scenario, API, game)
            if cmd not in API or cmd == "advance":
                raise ToolError(f"{cmd} is not supported in referee mode")
            # Preserve the historical refusal before loading the shared predicate.
            if cmd in self.SIEGE_ECONOMY_COMMANDS and not scenario["mvm"].get("siege_economy"):
                raise ToolError(f"{cmd} does not yet support player-aware execution")
            from mvm_commands import accepted_order
            if not accepted_order(cmd, scenario, API, game):
                raise ToolError(f"{cmd} does not yet support player-aware execution")
            method = getattr(game, "attack" if cmd == "attack_building" else cmd, None)
            if cmd == "find_sites":
                import real_game as real
                if set(args) - {"building", "limit", "near_x", "near_y"} or "building" not in args:
                    raise ToolError("find_sites accepts building, limit, near_x and near_y")
                x, y = args.get("near_x"), args.get("near_y")
                if (x is None) != (y is None) or (x is not None and (type(x) is not int or type(y) is not int)):
                    raise ToolError("near_x and near_y must be a pair of integers")
                try:
                    home, enemy = self.keeps[player], self.keeps[3 - player]
                    region = {}
                    for row in range(real.MAP_SIDE):
                        xs = [col for col in range(real.MAP_SIDE)
                              if (col - home[0]) ** 2 + (row - home[1]) ** 2 <=
                                 (col - enemy[0]) ** 2 + (row - enemy[1]) ** 2]
                        if xs:
                            region[row] = (xs[0], xs[-1])
                    return game.find_sites(args["building"], args.get("limit", 5),
                                           home if x is None else (x, y), player=player,
                                           region=region, probe_limit=None)
                except (GameError, TypeError) as exc:
                    raise ToolError(str(exc)) from None
            args = dict(args)
            for key in ("unit_ids", "engineer_ids"):
                if key in args and args[key] is None:
                    args[key] = list(self.selections[player])
            try:
                self.inspect.signature(method).bind(**args, player=player)
            except TypeError as exc:
                raise ToolError(str(exc)) from None
            # Reject malformed JSON arguments before they consume the order cap.
            integer_fields = {"x", "y", "x1", "x2", "y1", "y2", "target_id", "building_id",
                              "engine_id", "count", "qty", "limit", "near_x", "near_y"}
            for key, value in args.items():
                if key == "level" and ((cmd == "set_rations" and not isinstance(value, str)) or
                                       (cmd != "set_rations" and type(value) is not int)):
                    raise ToolError("level must be a ration name" if cmd == "set_rations" else "level must be an integer")
                if key in integer_fields and value is not None and type(value) is not int:
                    raise ToolError(f"{key} must be an integer")
                if key in {"unit_ids", "engineer_ids"} and (not isinstance(value, list) or
                        any(type(item) is not int for item in value)):
                    raise ToolError(f"{key} must be a list of integer ids")
                if key in {"waypoints", "points"} and value is not None and (
                        not isinstance(value, list) or any(not isinstance(point, (list, tuple)) or
                        len(point) != 2 or any(type(v) is not int or not 0 <= v < 400 for v in point)
                        for point in value)):
                    raise ToolError(f"{key} must be a list of map coordinate pairs")
                if key in {"x", "y", "x1", "x2", "y1", "y2"} and (type(value) is not int or not 0 <= value < 400):
                    raise ToolError(f"{key} must be a map coordinate")
                if key in {"building", "unit", "good", "stance", "kind"} and not isinstance(value, str):
                    raise ToolError(f"{key} must be a string")
                if key in {"open", "dig"} and type(value) is not bool:
                    raise ToolError(f"{key} must be true or false")
                if key == "count" and value is not None and value < 1:
                    raise ToolError("count must be positive")
            self._validate_peace(player, cmd, args)
            self._validate_target(player, cmd, args)
            if cmd in READS and cmd != "state":
                try:
                    return method(**args, player=player)
                except GameError as exc:
                    raise ToolError(str(exc)) from None
            if cmd == "state":
                from mvm_view import game_state
                view = game_state(game, player, self.cameras[player], self.full_hp[player])
                if self.peace:
                    view["peace_ticks_left"] = max(0, self.peace - game.tick)
                return view
            count = 1 + (len(args.get("waypoints") or []) if cmd == "move" else 0)
            used = sum(n for _, _, n in self.queues[player])
            cap = match_order_cap(min(*self.hints.values(), max(0, game.budget - game.tick)))
            if used + count > cap:
                raise ToolError(f"order cap exceeded ({cap} for the current slice limit)")
            self.queues[player].append((cmd, args, count))
            log.write("input", player=player, slice=self.slice, cmd=cmd, args=args)
            return {"queued": True, "queue_order": len(self.queues[player]) - 1}


referee = MatchReferee() if MVM else None

@mcp.custom_route("/health", methods=["GET"])
async def health(request: Request):
    return JSONResponse({"ok": True, "scenario": SCENARIO})


@mcp.custom_route("/finish", methods=["POST"])
async def finish(request: Request):
    """Collect hook (finish.py, after the agent stopped): run out the budget with no commands and sign
    the end entry. Needs the log key, which only the game container has."""
    if MVM:
        return JSONResponse({"error": "finish is disabled in referee matches"}, status_code=403)
    if not hmac.compare_digest(request.headers.get("x-bench-finish", "").encode(), FINISH_TOKEN.encode()):
        return JSONResponse({"error": "forbidden"}, status_code=403)
    if not hasattr(game, "finish"):
        return JSONResponse({"error": "this backend has no finish"}, status_code=404)
    if REALTIME:  # the agent is done: no more commands; the clock runs on until the run-out settles, then finish()
        start_clock()  # plays the rest fast
        game.rt_runout = True
        await asyncio.to_thread(clock["thread"].join)
    with lock:
        if game.finished:
            return JSONResponse({"error": "already finished"}, status_code=409)
        end = game.finish()
        for ev in game.events:
            log.write("event", **ev)
        game.events.clear()
        log.write("end", **end)
        (DATA_DIR / "state.json").write_text(json.dumps(game.state()))
    return JSONResponse({"result": end})


def _call(fn, body):
    try:
        return 200, {"result": fn(**body)}
    except (ToolError, TypeError) as e:  # refused, or bad or missing arguments
        return 400, {"error": str(e)}


@mcp.custom_route("/api/{cmd}", methods=["POST"])
async def api(request: Request):
    if MVM:
        player = referee.player(request)
        if player is None:
            return JSONResponse({"error": "unauthorized"}, status_code=401)
        try:
            body = await request.json() if await request.body() else {}
        except ValueError:
            return JSONResponse({"error": "bad JSON body"}, status_code=400)
        if not isinstance(body, dict):
            return JSONResponse({"error": "the body must be a JSON object of arguments"}, status_code=400)
        def referee_call():
            try:
                return 200, {"result": referee.call(player, request.path_params["cmd"], body)}
            except ToolError as exc:
                return 400, {"error": str(exc)}

        task = asyncio.create_task(asyncio.to_thread(referee_call))
        done, _ = await asyncio.wait({task}, timeout=5)
        if done:
            status, payload = task.result()
            return JSONResponse(payload, status_code=status)

        async def referee_keepalive():
            while not task.done():
                yield b" "
                await asyncio.wait({task}, timeout=5)
            yield json.dumps(task.result()[1]).encode()
        return StreamingResponse(referee_keepalive(), media_type="application/json")
    fn = API.get(request.path_params["cmd"])
    if fn is None:
        return JSONResponse({"error": f"unknown command; one of {sorted(API)}"}, status_code=404)
    try:
        body = await request.json() if await request.body() else {}
    except ValueError as e:
        return JSONResponse({"error": f"bad JSON body: {e}"}, status_code=400)
    if not isinstance(body, dict):
        return JSONResponse({"error": "the body must be a JSON object of arguments"}, status_code=400)
    task = asyncio.ensure_future(asyncio.to_thread(_call, fn, body))
    done, _ = await asyncio.wait({task}, timeout=5)
    if done:
        status, payload = task.result()
        return JSONResponse(payload, status_code=status)

    # Slow command (a long advance): proxies such as Harbor's egress control drop a connection that is
    # silent for ~15 s, so send a 200 with a space every 5 s, then the JSON ({"result"} or {"error"}).
    async def keepalive():
        while not task.done():
            yield b" "
            await asyncio.wait({task}, timeout=5)
        yield json.dumps(task.result()[1]).encode()
    return StreamingResponse(keepalive(), media_type="application/json")


if __name__ == "__main__":
    mcp.run("streamable-http", host="0.0.0.0", port=int(os.environ.get("PORT", 8000)), stateless_http=True)
