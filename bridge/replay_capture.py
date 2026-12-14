"""Live replay capture: the referee's per-slice state() snapshot as an unsigned replay-<episode>.jsonl (format 1).

On by default; STRONGHOLD_REPLAY_CAPTURE=0 (or false/off/no) turns it off. The referee builds each frame from data it
already holds (about 1 ms) and hands a finished line to a daemon writer thread, so file I/O never runs on the reply path.
Capture fails open: a clock, read or serialization error drops that frame with a marker; a full queue drops frames; a
writer error or a disk below FREE_RESERVE_BYTES stops capture. It never writes commands, events, error text or
transcripts: orders and events stay in the signed episode log and are merged at render time (eval.replay_viewer build).
The file is unsigned; the viewer re-validates every field before anything reaches a page.
"""
import json
import math
import os
import queue
import threading
import time
from pathlib import Path

CAPTURE_ENV = "STRONGHOLD_REPLAY_CAPTURE"
FORMAT = 1
MAP_SIZE = 400
# ponytail: fixed caps sized from ~260 units a seat at ~42 KB a frame; gzip or delta frames if real matches hit them.
MAX_FRAME_BYTES = 512 * 1024
MAX_MATCH_BYTES = 32 * 1024 * 1024
# ponytail: one fixed reserve for signed logs, results and ledgers; scale it with --jobs if many matches share a near-full disk.
FREE_RESERVE_BYTES = 256 * 1024 * 1024
# ponytail: 8 frames is ~1.6k game ticks of slack; a writer stalled longer than that loses frames, never the reply path.
QUEUE_FRAMES = 8
JOIN_TIMEOUT = 2.0  # seconds a warm reset waits for the previous episode's writer
PLAYER_FIELDS = ("gold", "population", "popularity", "housing", "tax", "rations", "idle_peasants", "lord_hp", "lord_max_hp")
REASONS = frozenset(("both lords dead", "lord dead", "lord health", "tick cap"))  # decide()'s reasons


def enabled():
    return os.environ.get(CAPTURE_ENV, "").strip().lower() not in ("0", "false", "off", "no")


def has_room(directory, nbytes):
    """True when writing nbytes still leaves FREE_RESERVE_BYTES free for signed output; False on any error."""
    try:
        st = os.statvfs(directory)
        return st.f_bavail * st.f_frsize - nbytes >= FREE_RESERVE_BYTES
    except Exception:
        return False


def frame_from_states(states):
    """A frame's players, units, buildings and engine crews from per-seat state() replies (live capture, and the
    Docker re-sim in eval.replay_viewer.capture_frames). Only these allow-listed fields are copied."""
    units, buildings, players, crew = {}, {}, {}, {}
    for seat, state in states.items():
        players[str(seat)] = {k: state.get(k) for k in PLAYER_FIELDS if state.get(k) is not None}
        enemy = state.get("enemy") or {}
        for view, owner in ((state, int(seat)), (enemy, 3 - int(seat))):
            observed = list(view.get("units") or [])
            if view is enemy or not observed:
                observed += [{"id": uid, "owner": g.get("owner", owner), "type": g.get("type"), "x": g.get("x"), "y": g.get("y")}
                             for g in view.get("unit_groups", []) for uid in g.get("unit_ids", [])]
            for u in observed:
                hp = u.get("hp")
                if hp is None and view is state and str(u.get("type", "")).lower() == "lord":
                    hp = state.get("lord_hp")
                units[u["id"]] = [u["id"], u.get("owner", owner), u.get("type"), u.get("x"), u.get("y"), hp]
                if u.get("crew") is not None:  # state() gives crew only for the seat's own engines
                    crew[str(u["id"])] = [u["crew"], u.get("max_crew")]
        for b in state.get("buildings", []) + enemy.get("buildings", []):
            buildings[b["id"]] = [b["id"], b.get("owner", int(seat)), b.get("type"), b.get("x"), b.get("y"), b.get("hp"), b.get("max_hp")]
    return {"players": players, "units": list(units.values()), "buildings": list(buildings.values()), "crew": crew}


def _number(v):
    return type(v) is int or (type(v) is float and math.isfinite(v))


def public_outcome(outcome):
    """A match result reduced to gameplay fields; a referee failure becomes {"status": "error"} with no message.
    Shared by live capture and the episode converter (eval.replay_viewer)."""
    if not isinstance(outcome, dict):
        return None
    if "error" in outcome or "winner" not in outcome:
        return {"status": "error"}
    out = {"status": "finished", "winner": outcome["winner"] if outcome["winner"] in (1, 2) else None,
           "reason": outcome.get("reason") if outcome.get("reason") in REASONS else "other"}
    if outcome.get("tiebreak") == "lord_health":
        out["tiebreak"] = "lord_health"
    for k in ("health", "full_health"):
        if isinstance(outcome.get(k), dict):
            out[k] = {p: outcome[k][p] for p in ("1", "2") if _number(outcome[k].get(p))}
    return out


def static_layer(pid):
    """Ground once per match: one char a tile (~ water/moat, f farmland, T trees, ^ rock, , farmable, . land, ' ' off
    map; walls and buildings are per-frame) and elevation as one hex digit a tile (16 levels). None without a game."""
    if pid is None:
        return {"terrain": None, "elevation": None}
    try:
        from . import memory
    except ImportError:
        import memory
    t = memory.Terrain(pid)
    terrain, elevation = [], []
    for y in range(memory.MAP_SIDE):
        row, hrow = [" "] * memory.MAP_SIDE, [" "] * memory.MAP_SIDE
        for i in range(t.row_lo[y], t.row_hi[y]):
            x, lg = i - t.row_start[y], t.logic[i]
            if not 0 <= x < memory.MAP_SIDE:
                continue
            row[x] = ("~" if not lg & memory.L_LAND or lg & memory.L_MOAT else "f" if lg & memory.L_FARMLAND
                      else "T" if lg & memory.L_TREES else "^" if lg & memory.L_BLOCKED & ~memory.L_BUILDING
                      else "," if t.logic2[i] & memory.FARMABLE else ".")
            hrow[x] = "0123456789abcdef"[t.height[i] >> 4]
        terrain.append("".join(row))
        elevation.append("".join(hrow))
    return {"terrain": terrain, "elevation": elevation}


def _line(row):
    return json.dumps(row, separators=(",", ":"), allow_nan=False) + "\n"


class ReplayCapture:
    """One episode's replay file. The referee calls frame() once per resolved slice (it never raises) and finish() at
    match end (it never blocks). Construction does no file I/O; the writer thread opens the file on its first line."""

    def __init__(self, path, pid, scenario, seed, budget, episode_mac, clock=time.perf_counter_ns):
        cfg = scenario.get("mvm", scenario)
        # Everything the writer thread reads is copied here as immutable values: it never touches the game or the referee.
        self.path, self.pid, self.clock = Path(path), pid, clock
        self.meta = json.dumps({"scenario": scenario.get("scenario_name"), "map": scenario.get("save"), "seed": seed,
                                "slice_ticks": cfg.get("slice_ticks"), "ai_seat": cfg.get("ai_seat"), "tick_budget": budget,
                                "episode_mac": episode_mac}, default=str)
        self.queue = queue.Queue(QUEUE_FRAMES)
        self.walls, self.size, self.lost, self.closed, self.stopped = None, 0, [], False, False
        self.thread = threading.Thread(target=self._run, name="replay-capture", daemon=True)
        self.thread.start()

    def _row(self, slice_, snapshot, over, forts):
        world = frame_from_states(dict(enumerate(snapshot["state"], 1)))
        row = {"kind": "frame", "slice": slice_, "tick": snapshot["tick"], **world, "match_over": public_outcome(over)}
        if forts is not None:  # the referee's per-slice fort scan already lists each seat's wall tiles
            walls = {str(p): sorted([k[1], k[2]] for k in forts[p] if k[0] == "wall") for p in (1, 2)}
            if walls != self.walls:
                row["walls"], self.walls = walls, walls
        return row

    def frame(self, slice_, snapshot, over, forts=None):
        """Build and serialize this slice's frame on the caller's thread, then queue the finished str. A str is immutable,
        so later changes to the snapshot, forts or outcome can never reach the file. Never raises, never blocks."""
        try:
            if self.closed or self.stopped:
                return
            stage = "clock"
            try:
                started = self.clock()
                stage = "read"
                row = self._row(slice_, snapshot, over, forts)
                stage = "clock"
                row["cost_us"] = (self.clock() - started) // 1000
                stage = "serialize"
                line = _line(row)
            except Exception:
                line = _line({"kind": "dropped", "slice": slice_, "reason": stage})
                self.walls = None  # the next kept frame restates walls
            if len(line) > MAX_FRAME_BYTES:
                line = _line({"kind": "dropped", "slice": slice_, "reason": "frame_size"})
                self.walls = None
            line = "".join(_line({"kind": "dropped", "slice": s, "reason": "queue_full"}) for s in self.lost) + line
            if self.size + len(line) > MAX_MATCH_BYTES - 256:  # keep room for the end marker
                line = _line({"kind": "capture_end", "slice": slice_, "reason": "match_size"})
                self.closed = True
            try:
                self.queue.put_nowait(line)
                self.size += len(line)  # ensure_ascii: one byte a char
                self.lost = []
            except queue.Full:  # a stalled writer costs this frame, never the caller's time
                self.lost.append(slice_)
                self.walls = None
        except Exception:
            self.stopped = True

    def finish(self):
        """Match over: the writer drains what is queued, then exits. Never blocks."""
        self.closed = True
        try:
            self.queue.put_nowait(None)
        except Exception:
            pass

    def close(self, timeout=JOIN_TIMEOUT):
        """finish(), then wait at most `timeout` seconds for the writer (warm reset and tests only)."""
        self.finish()
        self.thread.join(timeout)

    def _run(self):
        f = None
        try:
            # Exit on the sentinel, or once closed and drained (finish() could not queue the sentinel into a full queue).
            while not (self.closed and self.queue.empty()):
                try:
                    line = self.queue.get(timeout=0.2)
                except queue.Empty:
                    continue
                if line is None:
                    return
                if f is None:
                    try:
                        static = static_layer(self.pid)
                    except Exception:  # a failed ground read costs the backdrop, not the replay
                        static = {"terrain": None, "elevation": None}
                    header = _line({"kind": "header", "format": FORMAT, **json.loads(self.meta), "static": static,
                                    "sources": [{"kind": "capture"}]})
                    self.path.parent.mkdir(parents=True, exist_ok=True)
                    if not has_room(self.path.parent, len(header) + len(line)):
                        return
                    f = self.path.open("x", encoding="utf-8")
                    f.write(header)
                elif not has_room(self.path.parent, len(line)):
                    return  # signed output keeps the last FREE_RESERVE_BYTES
                f.write(line)
                f.flush()
        except Exception:
            pass  # a writer error ends capture for the episode; play never sees it
        finally:
            self.stopped = True
            try:
                if f is not None:
                    f.close()
            except Exception:
                pass
