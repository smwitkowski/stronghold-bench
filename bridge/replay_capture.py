"""Live replay capture: the referee's per-slice state() snapshot as an unsigned replay-<episode>.jsonl (format 1).

On by default; STRONGHOLD_REPLAY_CAPTURE=0 (or false/off/no) turns it off. Capture only reads what the referee already
computed while the game is paused at a slice boundary. It fails open: a clock, read or serialization error drops that
frame with a marker row; an I/O error stops capture for the match. It never writes commands, events, error text or
transcripts: orders and events stay in the signed episode log and are merged at render time (eval.replay_viewer build).
"""
import json
import math
import os
import time
from pathlib import Path

CAPTURE_ENV = "STRONGHOLD_REPLAY_CAPTURE"
FORMAT = 1
MAP_SIZE = 400
# ponytail: fixed caps sized from ~260 units a seat at ~42 KB a frame; gzip or delta frames if real matches hit them.
MAX_FRAME_BYTES = 512 * 1024
MAX_MATCH_BYTES = 32 * 1024 * 1024
PLAYER_FIELDS = ("gold", "population", "popularity", "housing", "tax", "rations", "idle_peasants", "lord_hp", "lord_max_hp")
REASONS = frozenset(("both lords dead", "lord dead", "lord health", "tick cap"))  # decide()'s reasons


def enabled():
    return os.environ.get(CAPTURE_ENV, "").strip().lower() not in ("0", "false", "off", "no")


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


def static_layer(game):
    """Ground once per match: one char a tile (~ water/moat, f farmland, T trees, ^ rock, , farmable, . land, ' ' off
    map; walls and buildings are per-frame) and elevation as one hex digit a tile (16 levels). None without a game."""
    if not hasattr(game, "pid"):
        return {"terrain": None, "elevation": None}
    try:
        from . import memory
    except ImportError:
        import memory
    t = memory.Terrain(game.pid)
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


class ReplayCapture:
    """One match's replay file. The referee calls frame() once per resolved slice and drops the capture if it raises."""

    def __init__(self, path, game, scenario, seed, clock=time.perf_counter_ns):
        self.path, self.game, self.scenario, self.seed, self.clock = Path(path), game, scenario, seed, clock
        self.f, self.size, self.walls, self.closed = None, 0, None, False

    def _header(self):
        cfg = self.scenario.get("mvm", self.scenario)
        gaps = ["no orders or events here: eval.replay_viewer build merges them from the signed episode log",
                "P1/P2 is an owner filter, not the seat's camera"]
        try:
            static = static_layer(self.game)
        except Exception:  # a failed ground read costs the backdrop, not the replay
            static = {"terrain": None, "elevation": None}
        if static["terrain"] is None:
            gaps.append("no terrain layer")
        try:
            from .memory import BUILDINGS
        except ImportError:
            from memory import BUILDINGS
        seats = {"1": "seat 1", "2": "cpu" if cfg.get("ai_seat") == 2 else "seat 2"}
        return {"kind": "header", "format": FORMAT, "match": self.path.name.removeprefix("replay-").removesuffix(".jsonl"),
                "scenario": self.scenario.get("scenario_name"), "map": self.scenario.get("save"), "seed": self.seed,
                "seats": seats, "outcome": None, "slice_ticks": cfg.get("slice_ticks"),
                "tick_budget": getattr(self.game, "budget", None), "map_size": MAP_SIZE, "view": "god", "visibility": None,
                "static": static, "types": {}, "building_sides": {name: side for name, (_, side) in BUILDINGS.items()},
                "sources": [{"kind": "capture"}], "gaps": gaps}

    def _row(self, slice_, snapshot, over, forts):
        world = frame_from_states(dict(enumerate(snapshot["state"], 1)))
        row = {"kind": "frame", "slice": slice_, "tick": snapshot["tick"], **world, "match_over": public_outcome(over)}
        if forts is not None:  # the referee's per-slice fort scan already lists each seat's wall tiles
            walls = {str(p): sorted([k[1], k[2]] for k in forts[p] if k[0] == "wall") for p in (1, 2)}
            if walls != self.walls:
                row["walls"], self.walls = walls, walls
        return row

    @staticmethod
    def _line(row):
        return json.dumps(row, separators=(",", ":"), allow_nan=False) + "\n"

    def frame(self, slice_, snapshot, over, forts=None):
        """Append one frame. Clock, read and serialization errors drop only this frame; an I/O error raises."""
        if self.closed:
            return
        if self.f is None:
            self.f = self.path.open("x", encoding="utf-8")
            self._write(self._line(self._header()))
        stage = "clock"
        try:
            started = self.clock()
            stage = "read"
            row = self._row(slice_, snapshot, over, forts)
            stage = "clock"
            row["cost_us"] = (self.clock() - started) // 1000
            stage = "serialize"
            line = self._line(row)
        except Exception:
            line = self._line({"kind": "dropped", "slice": slice_, "reason": stage})
            self.walls = None  # the next kept frame restates walls
        if len(line) > MAX_FRAME_BYTES:
            line = self._line({"kind": "dropped", "slice": slice_, "reason": "frame_size"})
            self.walls = None
        if self.size + len(line) > MAX_MATCH_BYTES - 256:  # keep room for the end marker
            self._write(self._line({"kind": "capture_end", "slice": slice_, "reason": "match_size"}))
            self.close()
            return
        self._write(line)

    def _write(self, line):
        self.f.write(line)
        self.f.flush()
        self.size += len(line)  # ensure_ascii: one byte a char

    def close(self):
        """Never raises; later frame() calls do nothing."""
        f, self.f, self.closed = self.f, None, True
        try:
            if f is not None:
                f.close()
        except Exception:
            pass
