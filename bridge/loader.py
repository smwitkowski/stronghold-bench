"""Game save loading helpers."""
import os
import signal
import subprocess

try:
    from . import memory as real
except ImportError:
    import memory as real

load_save = real.load_save




def set_starting_gold(game, real, amount=2000):
    before = {p: real.gold(game.pid, p) for p in (1, 2)}
    for p in (1, 2):
        real.ui_write(real.STOCK + (p - 1) * real.STRIDE + 4 * real.GOODS["gold"], amount, pid=game.pid)
    after = {p: real.gold(game.pid, p) for p in (1, 2)}
    if any(value != amount for value in after.values()):
        raise RuntimeError(f"MVM starting gold setup failed: {after}")
    return before, after


SETTLE_TICKS = 400  # setup ticks, both seats idle: the disbanded men reach the fire and the starting goods arrive
FOOD_START = ("granary", "apple_orchard")  # what the save's former AI (seat 2) had built before the save was taken


def _side(game, real):
    out = {}
    for p in (1, 2):
        st = real.read_state(game.pid, player=p)
        units = {}
        for u in real.units(game.pid):
            if u["owner"] == p:
                name = real.UNIT_NAMES.get(u["type"])
                if name:
                    units[name] = units.get(name, 0) + 1
        built = sorted(b["type"] for b in real.buildings(game.pid, real.Terrain(game.pid), game.bt_names) if b["owner"] == p)
        out[p] = {"tax": st["tax"], "popularity": st["popularity"], "buildings": built, "units": units}
    return out


def equalize_start(game, real, keeps):
    """mvm.equal_start: make seat 1 start with what seat 2 has. The save was taken after the former AI (seat 2) made
    its opening, so seat 2 has a granary, an apple orchard, tax +1 and 9 spearmen where seat 1 has no food buildings,
    tax 0 and 5 archers. Seat 1 gets the same two buildings (ordered as player 1, paid in wood as seat 2 paid), seat 2
    gets seat 1's tax, and the starting troops that differ are disbanded (seat 1's archers, as many of seat 2's
    spearmen), which leaves each seat the spearmen the game sends in. SETTLE_TICKS setup ticks
    apply the orders and let them settle before either player looks; they are not match ticks (start_tick moves
    with them). Not equalized: the estates and the building
    sites."""
    before = _side(game, real)
    for kind in FOOD_START:
        if kind in before[2]["buildings"] and kind not in before[1]["buildings"]:
            site = game.find_sites(kind, limit=1, near=keeps[1], player=1)
            if not site:
                raise RuntimeError(f"MVM equal start: no site for seat 1's {kind}")
            game.build(kind, site[0]["x"], site[0]["y"], player=1)
    real.set_tax(real.read_state(game.pid, player=1)["tax"], game.pid, player=2)
    army = {p: sorted((u["id"], real.UNIT_NAMES.get(u["type"])) for u in real.units(game.pid)
                      if u["owner"] == p and real.UNIT_NAMES.get(u["type"]) not in (None, "lord")) for p in (1, 2)}
    odd = [i for i, kind in army[1] if kind != "spearman"]
    if odd:
        game.disband(odd, player=1)
        game.disband([i for i, kind in army[2] if kind == "spearman"][:len(odd)], player=2)
    # Setup orders must enter the game before the ticks that settle them.
    game.flush_deferred_effects()
    real.advance(SETTLE_TICKS, game.pid)
    game.start_tick += SETTLE_TICKS
    game._resolve_pending()
    pop = max(real.read_state(game.pid, player=p)["popularity"] for p in (1, 2))
    for p in (1, 2):
        real.ui_write(real.POPULARITY_X100 + (p - 1) * real.STRIDE, int(round(pop * 100)), pid=game.pid)
    after = _side(game, real)
    return {"before": before, "after": after}


MODAL_IN_GAME_OPTIONS = 5


def _reap_pid(pid, timeout=5):
    """Reap zombie children when server.py runs as PID 1 inside the container."""
    def gone():
        while True:
            try:
                wpid, _ = os.waitpid(-1, os.WNOHANG)
                if wpid == 0:
                    break
            except ChildProcessError:
                break
        st = real._proc(pid, "statm")
        return not st or st.startswith("0 ")
    real.wait_for(gone, timeout, "game process to exit")


def reload_save(name, speed=1000, timeout=180, seed=None, *, start_tick=None):
    """Reload a save in-process (~1-2s), falling back to a reaped Wine restart if needed.

    Pass the original saved tick as ``start_tick`` when reloading the same save;
    setup/settling ticks must not be included in this value.
    """
    pid = real.game_pid()
    mem_fn = getattr(real, "_memory", None)
    draw_addr = mem_fn(pid).address("draw every") if callable(mem_fn) else None
    draw_after = max(1, int(os.environ.get("BENCH_DRAW_EVERY", "1000")))
    if draw_addr is not None:
        real.write_i32(pid, draw_addr, 1)
    real.write_i32(pid, real.target_address(pid), 0)
    try:
        modal_none = getattr(real, "MODAL_NONE", 0)
        if real.i32(pid, real.MENU) == real.MENU_IN_GAME and real.i32(pid, real.MODAL) == modal_none:
            real._xdo("keydown", "Escape")
            import time as _time
            _time.sleep(0.15)
            real._xdo("keyup", "Escape")
        real.wait_for(lambda: real.i32(pid, real.MODAL) in (MODAL_IN_GAME_OPTIONS, real.MODAL_OPTIONS),
                      min(timeout, 5), "Game Options dialog")
    except (real.RealGameError, subprocess.CalledProcessError):
        os.kill(int(pid), signal.SIGTERM)
        try:
            _reap_pid(pid, 5)
        except real.RealGameError:
            os.kill(int(pid), signal.SIGKILL)
            _reap_pid(pid, 5)
        cached = real._process_memories.pop(str(pid), None)
        if cached is not None:
            cached.close()
        subprocess.Popen(["wine", "Stronghold Crusader.exe", "--ucp-no-security"],
                         cwd="/opt/crusader", start_new_session=True)
        pid = load_save(name, speed=speed, timeout=timeout, seed=seed)
    else:
        in_game_modal = real.i32(pid, real.MODAL) == MODAL_IN_GAME_OPTIONS
        open_load_xy = (512, 260) if in_game_modal else (509, 305)
        confirm_load_xy = (306, 440) if in_game_modal else (306, 503)
        real._click_until(pid, open_load_xy,
                          lambda: real.i32(pid, real.MODAL) == real.MODAL_LOAD and real.i32(pid, real.RESOURCES) > 0,
                          "Load dialog")
        names = real.LAST_LOAD_LIST = real.save_names(pid)
        if names.count(name) != 1:
            raise real.RealGameError(f"save {name!r} is not in the load list exactly once: {names}")
        row = names.index(name)
        while row - real.i32(pid, real.LOAD_SEL_OFFSET) >= real.LOAD_ROWS:
            off = real.i32(pid, real.LOAD_SEL_OFFSET)
            real._click_until(pid, (812, 545), lambda: real.i32(pid, real.LOAD_SEL_OFFSET) > off,
                              "load list to scroll")
        y = real.LOAD_ROW0_Y + real.LOAD_ROW_H * (row - real.i32(pid, real.LOAD_SEL_OFFSET))
        real._click_until(pid, (560, y),
                          lambda: real.i32(pid, real.LOAD_SEL_INDEX) + real.i32(pid, real.LOAD_SEL_OFFSET) == row,
                          f"row {row} selected")
        if real.save_names(pid)[real.i32(pid, real.LOAD_SEL_INDEX) + real.i32(pid, real.LOAD_SEL_OFFSET)] != name:
            raise real.RealGameError(f"selected row is not {name!r}")
        if seed:
            real.write_i32(pid, real.seed_slot_address(pid), seed)
        # Keep draw_every=1 until the Load click completes and the reloaded match pauses.
        real._click_until(pid, confirm_load_xy, lambda: real.i32(pid, real.MODAL) != real.MODAL_LOAD,
                          "Load to start")
        real.wait_for(lambda: real.i32(pid, real.MENU) == real.MENU_IN_GAME and
                      real.i32(pid, real.TICK) > 0 and real.i32(pid, real.PAUSED) == 1,
                      timeout, "loaded match to pause before its first tick")
        if draw_addr is not None:
            real.write_i32(pid, draw_addr, draw_after)
        real.write_i32(pid, real.SPEED, speed)
    tick = real.i32(pid, real.TICK)
    if start_tick is not None and tick != start_tick:
        raise real.RealGameError(f"reloaded save tick {tick} does not match original {start_tick}")
    return pid
