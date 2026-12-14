"""HTTP transport for the lockstep referee."""
import asyncio
import hashlib
import hmac
import json
import os
from contextlib import asynccontextmanager
from pathlib import Path

from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import JSONResponse, StreamingResponse
from starlette.routing import Route

try:
    from . import rpc_timing
    from .errors import GameError
    from .referee import ADMISSION_ENV, FLUSH_ORDER_ENV, MatchReferee, disable_pvp_ai
except ImportError:
    import rpc_timing
    from errors import GameError
    from referee import ADMISSION_ENV, FLUSH_ORDER_ENV, MatchReferee, disable_pvp_ai


def reset_token(key):
    return hmac.new(key, b"reset", hashlib.sha256).hexdigest()


@asynccontextmanager
async def lifespan(app):
    if app.state.referee is None:
        app.state.referee, app.state.key = await asyncio.to_thread(create_runtime)
    yield


def create_app(referee=None, key=None, *, timings=None):
    """timings: an optional rpc_timing.ServerTimings for private in-process diagnostics. Server capture stays
    opt-in until it has a private sink; include_probes adds clock reads under the bridge lock whose overhead
    has not been measured."""
    app = Starlette(lifespan=lifespan)
    app.state.referee = referee
    app.state.key = key

    async def health(request):
        ref = app.state.referee
        result = {"ok": ref is not None}
        if ref is not None:
            result["scenario"] = ref.scenario.get("scenario_name")
            if hasattr(ref, "flush_order"):  # playback checks it; an image without the field flushes in arrival order
                result["flush_order"] = ref.flush_order
            if hasattr(ref, "admission"):  # likewise: an image without the field admits under "arrival"
                result["admission"] = ref.admission
        return JSONResponse(result)

    async def stream_call(fn, *args):
        async def stream():
            task = asyncio.create_task(asyncio.to_thread(fn, *args))
            while not task.done():
                done, _ = await asyncio.wait({task}, timeout=1)
                if not done:
                    yield b" "
            try:
                result = task.result()
                yield json.dumps(result).encode()
            except Exception as exc:
                yield json.dumps({"error": str(exc), "stage": "exec"}).encode()
        return StreamingResponse(stream(), media_type="application/json")

    async def api(request):
        if timings is not None:
            arrived = rpc_timing.perf_counter_ns()
        ref = app.state.referee
        if ref is None:
            return JSONResponse({"error": "referee unavailable"}, status_code=503)
        player = ref.player(request)
        if player is None:
            return JSONResponse({"error": "unauthorized"}, status_code=401)
        try:
            body = await request.body()
            args = json.loads(body) if body else {}
            if not isinstance(args, dict):
                raise ValueError("body must be an object")
        except (ValueError, json.JSONDecodeError):
            return JSONResponse({"error": "invalid JSON object", "stage": "parse"}, status_code=400)
        cmd = request.path_params["cmd"]
        if cmd == "end_turn":
            return await stream_call(ref.call, player, cmd, args)
        try:
            if timings is not None:
                return JSONResponse(await asyncio.to_thread(timings.dispatch, arrived, rpc_timing.perf_counter_ns(),
                                                            ref.call, player, cmd, args))
            return JSONResponse(await asyncio.to_thread(ref.call, player, cmd, args))
        except (GameError, ValueError, TypeError) as exc:
            return JSONResponse({"error": str(exc), "stage": "submit"}, status_code=400)

    async def reset(request):
        if app.state.referee is None or app.state.key is None:
            return JSONResponse({"error": "referee unavailable"}, status_code=503)
        auth = request.headers.get("authorization", "")
        token = auth[7:] if auth.startswith("Bearer ") else request.headers.get("x-bench-reset", "")
        if not hmac.compare_digest(token, reset_token(app.state.key)):
            return JSONResponse({"error": "unauthorized"}, status_code=401)
        try:
            body = await request.body()
            args = json.loads(body) if body else {}
            if not isinstance(args, dict) or set(args) - {"scenario", "seed"}:
                raise ValueError("invalid reset arguments")
        except (ValueError, json.JSONDecodeError) as exc:
            return JSONResponse({"error": str(exc), "stage": "parse"}, status_code=400)
        return await stream_call(lambda: app.state.referee.reset(**args))

    app.routes.extend([Route("/health", health), Route("/api/{cmd}", api, methods=["POST"]), Route("/reset", reset, methods=["POST"])])
    return app


def create_runtime():
    try:
        from .game import Game
        from . import loader, memory
    except ImportError:
        from game import Game
        import loader, memory
    scenario_dir = Path(os.environ.get("SCENARIO_DIR", Path(__file__).parent / "scenarios"))
    def load(name):
        if not isinstance(name, str) or not name or Path(name).name != name:
            raise ValueError("invalid scenario name")
        raw = (scenario_dir / (name + ".json")).read_bytes()
        scenario = json.loads(raw)
        scenario["scenario_name"] = name
        scenario["scenario_sha256"] = hashlib.sha256(raw).hexdigest()
        return scenario
    name = os.environ["SCENARIO"]
    scenario = load(name)
    seed = int(os.environ.get("SEED", scenario.get("seed", 1)))
    key = (os.environ.get("BENCH_LOG_KEY") or (Path(__file__).parent / "log.key").read_text().strip()).encode()
    def prepare(game, config):
        disable_pvp_ai(game, config)
        if config.get("aic_override") and hasattr(game, "pid"):
            try:
                from . import aic
            except ImportError:
                import aic
            seat = config.get("mvm", config).get("ai_seat", 2) or 2
            aic.apply_aic_override(game.pid, config["aic_override"], seat=seat)
        game._snapshot_stock()
        if "start_gold" in config:
            loader.set_starting_gold(game, memory, config["start_gold"])
            game._snapshot_stock()
        if config.get("equal_start"):
            terrain = memory.Terrain(game.pid)
            keeps = {b["owner"]: (b["x"], b["y"]) for b in memory.buildings(game.pid, terrain, game.bt_names)
                     if b["type"] == "keep" and b["owner"] in (1, 2)}
            if set(keeps) != {1, 2}:
                raise GameError("equal start requires both keeps")
            loader.equalize_start(game, memory, keeps)
        return game

    game = prepare(Game(scenario, seed), scenario)
    def warm(old, new_scenario, new_seed):
        pid = loader.reload_save(new_scenario["save"], speed=new_scenario.get("speed", 1000),
                                 seed=new_seed, start_tick=old.saved_tick if old.save == new_scenario["save"] else None)
        return prepare(Game(new_scenario, new_seed, pid=pid), new_scenario)
    # Replays live outside DATA_DIR so retrieving the signed logs never has to copy, or wait for, an unsigned capture.
    ref = MatchReferee(game, scenario, seed, key, os.environ.get("DATA_DIR", "/var/lib/bench"), game_factory=warm, scenario_loader=load,
                       replay_dir=os.environ.get("REPLAY_DIR", "/var/lib/bench-replay"),
                       # Unset: the referee's FLUSH_ORDER / ADMISSION. A replay of a log from before a stamp sets "arrival".
                       **{name: os.environ[env] for name, env in (("flush_order", FLUSH_ORDER_ENV), ("admission", ADMISSION_ENV))
                          if os.environ.get(env)})
    for p in (1, 2):
        ref.tokens[p] = os.environ.get(f"BENCH_P{p}_TOKEN", ref.tokens[p])
    return ref, key


app = create_app()

if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="0.0.0.0", port=int(os.environ.get("PORT", "8000")))
