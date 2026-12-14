"""Live replay capture: the referee's per-slice state() snapshot as an unsigned replay-<episode>.jsonl (format 1).

On by default; STRONGHOLD_REPLAY_CAPTURE=0 (or false/off/no) turns it off. The referee builds each frame from data it
already holds (about 1 ms) and hands a finished line to a daemon writer thread, so file I/O never runs on the reply path.
Capture fails open: a clock, read or serialization error drops that frame with a marker; a full queue drops frames (the
writer marks them); a writer error or a disk below FREE_RESERVE_BYTES stops capture. It never writes commands, events, error text or
transcripts: orders and events stay in the signed episode log and are merged at render time (eval.replay_viewer build).
The file is unsigned; each frame carries the fingerprint the referee signs for its slice, and the viewer keeps only
frames whose fingerprint matches the verified episode, after re-validating every field.
"""
import collections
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
END_ROOM = 64  # bytes kept under MAX_MATCH_BYTES for the capture_end marker
# The header row's exact keys: the host export replaces a file only if its first row has exactly these.
HEADER_KEYS = frozenset(("kind", "format", "scenario", "map", "seed", "slice_ticks", "ai_seat", "tick_budget", "static", "sources"))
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


def void_border(terrain, elevation=None):
    """The off-map band as ' ' (the off-map glyph), so it never draws as water. A map smaller than the 400 array sits in
    it as a concentric diamond, which is a constant inset on every row: each row starts and ends with the same number of
    non-land tiles (52 on Love Thy Neighbour, 2 on a full-size map). That number is the shortest such run on any row
    holding land; a river reaching the edge only lengthens a run, so it never widens the band (no flood fill). Shared by
    capture (static_layer) and the viewer's projection, so captures made before this rule render the same. Idempotent.
    ponytail: a map ringed entirely by sea would lose its outer sea to the band; read the map size if one ever is."""
    if not terrain:
        return terrain, elevation
    runs = [n for r in terrain if (s := r.strip(" ")).strip("~") for n in (len(s) - len(s.lstrip("~")), len(s) - len(s.rstrip("~")))]
    band = min(runs, default=0)
    if not band:
        return terrain, elevation

    def cut(row, lo, hi):
        if hi <= lo:  # an all-padding row has nothing to trim
            return row
        a = min(lo + band, hi)
        z = max(hi - band, a)
        return row[:lo] + " " * (a - lo) + row[a:z] + " " * (hi - z) + row[hi:]
    bounds = [(len(r) - len(r.lstrip(" ")), len(r.rstrip(" "))) for r in terrain]
    return ([cut(r, *b) for r, b in zip(terrain, bounds)],
            None if elevation is None else [cut(r, *b) for r, b in zip(elevation, bounds)])


def static_layer(pid):
    """Ground once per match: one char a tile (~ water/moat, f farmland, T trees, ^ rock, , farmable, . land, ' ' off
    map, including the band outside a smaller map's diamond: void_border; walls and buildings are per-frame) and
    elevation as one hex digit a tile (16 levels). None without a game."""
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
    terrain, elevation = void_border(terrain, elevation)
    return {"terrain": terrain, "elevation": elevation}


def _line(row):
    return json.dumps(row, separators=(",", ":"), allow_nan=False) + "\n"


class ReplayCapture:
    """One episode's replay file. The referee calls frame() once per resolved slice (it never raises or blocks) and
    finish() at match end (never blocks). Construction only creates the directory, so the exporter can find it at
    once; the writer thread opens the file on its first line. The writer alone writes loss markers and enforces
    MAX_MATCH_BYTES, header included."""

    def __init__(self, path, pid, scenario, seed, budget, clock=time.perf_counter_ns):
        cfg = scenario.get("mvm", scenario)
        # Everything the writer thread reads is copied here as immutable values: it never touches the game or the referee.
        self.path, self.pid, self.clock = Path(path), pid, clock
        self.meta = json.dumps({"scenario": scenario.get("scenario_name"), "map": scenario.get("save"), "seed": seed,
                                "slice_ticks": cfg.get("slice_ticks"), "ai_seat": cfg.get("ai_seat"), "tick_budget": budget},
                               default=str)
        self.path.parent.mkdir(parents=True, exist_ok=True)  # before any slow ground read: the exporter polls this dir
        self.queue = queue.Queue(QUEUE_FRAMES)
        self.lost = collections.deque()  # slices a full queue refused; appended here, written by the writer
        self.walls, self.closed, self.stopped, self.retired = None, False, False, False
        self.thread = threading.Thread(target=self._run, name="replay-capture", daemon=True)
        self.thread.start()

    def _row(self, slice_, snapshot, over, forts, fingerprint):
        world = frame_from_states(dict(enumerate(snapshot["state"], 1)))
        # fingerprint: the hash the referee signs into this slice's log row; the viewer keeps only frames that match it
        row = {"kind": "frame", "slice": slice_, "tick": snapshot["tick"], "fingerprint": fingerprint, **world,
               "match_over": public_outcome(over)}
        if forts is not None:  # the referee's per-slice fort scan already lists each seat's wall tiles
            walls = {str(p): sorted([k[1], k[2]] for k in forts[p] if k[0] == "wall") for p in (1, 2)}
            if walls != self.walls:
                row["walls"], self.walls = walls, walls
        return row

    def frame(self, slice_, snapshot, over, forts=None, fingerprint=None):
        """Build and serialize this slice's frame on the caller's thread, then queue the finished str. A str is immutable,
        so later changes to the snapshot, forts or outcome can never reach the file. Never raises, never blocks."""
        try:
            if self.closed or self.stopped:
                return
            stage = "clock"
            try:
                started = self.clock()
                stage = "read"
                row = self._row(slice_, snapshot, over, forts, fingerprint)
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
            try:
                self.queue.put_nowait((slice_, line))
            except queue.Full:  # a stalled writer costs this frame, never the caller's time; the writer marks it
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

    def retire(self):
        """The game is about to be replaced (warm reset): a ground layer not read yet would come from the next game."""
        self.retired = self.closed = True  # closed even if finish() cannot queue its sentinel: the writer still exits
        self.finish()

    def close(self, timeout=JOIN_TIMEOUT):
        """finish(), then wait at most `timeout` seconds for the writer (warm reset, after retire(), and tests only)."""
        self.finish()
        self.thread.join(timeout)

    def _losses(self, before=None):
        """queue_full markers for refused slices before `before` (all of them when None), oldest first."""
        out = []
        while self.lost and (before is None or self.lost[0] < before):
            out.append(_line({"kind": "dropped", "slice": self.lost.popleft(), "reason": "queue_full"}))
        return "".join(out)

    def _header(self):
        try:
            static = static_layer(self.pid)
        except Exception:  # a failed ground read costs the backdrop, not the replay
            static = None
        if self.retired or static is None:  # read during or after a warm reload: possibly the next game's ground
            static = {"terrain": None, "elevation": None}
        return _line({"kind": "header", "format": FORMAT, **json.loads(self.meta), "static": static,
                      "sources": [{"kind": "capture"}]})

    def _run(self):
        f, size = None, 0
        try:
            while True:
                try:
                    item = self.queue.get(timeout=0.2)
                except queue.Empty:  # idle: everything queued is written, so every pending loss can be marked now
                    item = "idle"
                    # Exit only on closure seen first and an empty queue after it: frames are queued before finish()
                    # sets closed, so none can be left behind. Closure seen later waits for the next pass.
                    if self.closed:
                        try:
                            item = self.queue.get_nowait()
                        except queue.Empty:
                            item = "closed"
                done = item is None or item == "closed"
                text = self._losses(item[0] if isinstance(item, tuple) else None)
                text += item[1] if isinstance(item, tuple) else ""
                if text:
                    if f is None:
                        header = self._header()
                        if len(header) > MAX_MATCH_BYTES - END_ROOM or not has_room(self.path.parent, len(header) + len(text)):
                            return
                        f = self.path.open("x", encoding="utf-8")
                        f.write(header)
                        size = len(header)  # ensure_ascii: one byte a char
                    if size + len(text) > MAX_MATCH_BYTES - END_ROOM:  # the cap counts the header and every marker
                        f.write(_line({"kind": "capture_end", "reason": "match_size"}))
                        return
                    if not has_room(self.path.parent, len(text)):
                        return  # signed output keeps the last FREE_RESERVE_BYTES
                    f.write(text)
                    f.flush()
                    size += len(text)
                if done:
                    return
        except Exception:
            pass  # a writer error ends capture for the episode; play never sees it
        finally:
            self.stopped = True
            try:
                if f is not None:
                    f.close()
            except Exception:
                pass
