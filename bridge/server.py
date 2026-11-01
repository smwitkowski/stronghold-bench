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
ALLOWED = scenario.get("commands")  # the game-changing commands this task offers (None: all); reads and advance always work
seed = int(os.environ.get("SEED") or scenario.get("seed") or random.SystemRandom().randrange(2**31))
if scenario.get("backend") == "real":  # the actual game, under Wine in this container
    from real_game import Game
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
            if fn.__name__ == "advance":  # advance returns the events it crossed and where events(since=) goes on
                seq0 = log.seq
                out = run_cmd(**kw)
                return {**out, "events": [e for e in log.events[-200:] if e["seq"] >= seq0], "next_since": log.seq}
            return run_cmd(**kw)

        def run_cmd(**kw):
            if ALLOWED is not None and mutates and fn.__name__ not in (*ALLOWED, "advance"):  # what the task docs offer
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
    return [e for e in log.events if e["seq"] >= since]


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
    """Buy (qty > 0) or sell (qty < 0) at your market, in multiples of 5. Needs a market building."""
    return game.trade(good, qty)


@command()
def recruit(unit: str, count: int = 1) -> dict:
    """Recruit soldiers at your barracks for gold, one weapon (and armour) each and an idle peasant each, or Arabian
    mercenaries at your mercenary post for gold and an idle peasant each."""
    return game.recruit(unit, count)


@command()
def move(unit_ids: list[int], x: int, y: int) -> dict:
    """Send these of your soldiers (ids from state()['units']) to tile (x, y) as one group."""
    return game.move(unit_ids, x, y)


@command()
def attack(unit_ids: list[int], target_id: int) -> dict:
    """Order these of your soldiers to attack one enemy soldier (its id from state()['units'])."""
    return game.attack(unit_ids, target_id)


@command()
def attack_building(unit_ids: list[int], building_id: int) -> dict:
    """Order these of your soldiers to attack one enemy building (its id from state()['enemy']['buildings'])."""
    return game.attack(unit_ids, building_id=building_id)


@command()
def build_wall(x1: int, y1: int, x2: int, y2: int, kind: str = "wall") -> dict:
    """Build a straight horizontal or vertical line of stone wall (kind "wall") or of stairs leading up onto one of your
    walls (kind "stairs", starting next to the wall) from (x1, y1) to (x2, y2). Half a stone per tile."""
    return game.build_wall(x1, y1, x2, y2, kind)


def advance(ticks: int) -> dict:
    return game.rt_wait(ticks) if REALTIME else game.advance(ticks)


advance.__doc__ = ("Wait until the game clock, which runs on its own, has moved this many ticks (1..3000). It does not "
                   "move time." if REALTIME else "Run the game for this many ticks (1..3000). The only way time moves.") + \
    " Returns the tick, ticks_left, the events of those ticks and next_since for events(since=)."
command()(advance)


@mcp.custom_route("/health", methods=["GET"])
async def health(request: Request):
    return JSONResponse({"ok": True, "scenario": SCENARIO})


@mcp.custom_route("/finish", methods=["POST"])
async def finish(request: Request):
    """Collect hook (finish.py, after the agent stopped): run out the budget with no commands and sign
    the end entry. Needs the log key, which only the game container has."""
    if not hmac.compare_digest(request.headers.get("x-bench-finish", ""), FINISH_TOKEN):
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
