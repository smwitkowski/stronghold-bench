"""Full-state telemetry of a replayed match, read from the game's memory by the host (droplet, root), like film.py.

A replay re-issues the signed log's orders, so this costs no model calls and can be collected for any past match:

  python3 tools/mvm_league.py replay --run RUN --pair UNIT [--match M] --telemetry DIR   -> DIR/<match_id>.telemetry.json.gz

The file holds everything the match report and its map viewer draw (tools/mvm_report.py):
  grid       the map in the game's screen grid: w, h and one string per row, one character per cell
             (' ' off map, '.' land, '~' water, 't' trees, 'f' farmland, 'i' iron, '#' other blocked ground)
  frames     every STEP ticks: [tick, [[id, type, owner, u, v, hp], ...]] for every live unit
  buildings  at each slice end, when changed: [tick, [[id, type, owner, centre u, centre v, [[v, u0, u1], ...]], ...]]
             (the rows of cells the building stands on)
  economy    at each slice end: [tick, {seat: {gold, popularity, population, housing, tax, stock}}]
  building_hp at each slice end: [tick, [[id, hp, max_hp], ...]] for named buildings with footprints.
             Intermediate damage and repairs, wall HP and buildings with no footprint are not captured.
  terrain_layers  at each slice end when changed: [tick, rows], same dimensions and two-cell tiles as grid.
             ' ' off map, '.' land, '#' blocked ground, 'M' dug moat, '1'..'8' wall owner,
             'A'..'H' stairs owner, 'I'..'P' crenellated wall owner. Building footprints are separate.
             Low and ordinary walls are not distinguished. Ground is blocked only for water and logic bit 0x80;
             other placement restrictions, including farmland, are not proof of blocked movement. This is a
             conservative terrain proxy, not a verified implementation of the game's pathfinding.
u, v are screen-grid cells: the game draws tile (x, y) at pixel (16 u, 8 v), so the viewer's picture has the game's
own layout. Older telemetry remains readable, but files recorded before the stagger correction have shifted odd rows
and cannot reliably measure enclosure; re-record them for that analysis. Ticks are match ticks (0 at the first order).
Reads happen outside the game and change nothing; a sample
taken while a tick runs can mix two neighbouring ticks, which a viewer does not notice.
"""
import gzip
import json
import os
import sys
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
STEP = 20
GRID_WIDTH, GRID_HEIGHT = 404, 400


def screen_u(row, column):
    """Left screen cell of a camera tile; odd rows extend half a tile on each side."""
    return 2 * column + 2 - row % 2


def terrain_rows(g, terrain, cell, owners):
    """Encode current terrain in screen coordinates; building footprints remain a separate layer."""
    rows = [[" "] * GRID_WIDTH for _ in range(GRID_HEIGHT)]
    for y in range(g.MAP_SIDE):
        for i in range(terrain.row_lo[y], terrain.row_hi[y]):
            uv = cell.get((i - terrain.row_start[y], y))
            if uv is None:
                continue
            u, v = uv
            lg = terrain.logic[i]
            if lg & g.L_WALL:
                owner = owners[i] & 7
                base = ord("A") if lg & g.L_STAIRS else ord("I") if lg & g.L_CRENEL else ord("1")
                ch = chr(base + owner)
            elif lg & g.L_MOAT:
                ch = "M"
            elif not lg & g.L_LAND or lg & 0x80:
                ch = "#"
            else:
                ch = "."
            rows[v][u:u + 2] = [ch, ch]
    return ["".join(row) for row in rows]


class Recorder:
    def __init__(self, container, out, meta):
        sys.path.insert(0, str(ROOT / "tools"))
        os.environ["BENCH_CONTAINER_ID"] = container
        import film
        self.g, self.out, self.stop = film.g, Path(out), threading.Event()
        g = self.g
        self.pid = g.game_pid()
        cam = film.Camera(self.pid)
        self.names = {**g.BT_NAMES, **g.G2_BT, **g.G4_BT, **g.G5_BT}
        t = g.Terrain(self.pid)
        self.cell = {}
        rows = [[" "] * GRID_WIDTH for _ in range(GRID_HEIGHT)]
        for y in range(g.MAP_SIDE):
            for i in range(t.row_lo[y], t.row_hi[y]):
                x = i - t.row_start[y]
                if cam.row_start[y] + x not in cam.where:
                    continue
                r, c = cam.where[cam.row_start[y] + x]
                u = screen_u(r, c)
                self.cell[(x, y)] = (u, r)
                lg = t.logic[i]
                ch = ("~" if not lg & g.L_LAND else "t" if lg & g.L_TREES else "f" if lg & g.L_FARMLAND else
                      "i" if lg & g.L_IRON else "#" if lg & (g.L_BLOCKED | g.L_WALL) else ".")
                for du in (0, 1):  # a tile is two cells wide
                    if u + du < GRID_WIDTH:
                        rows[r][u + du] = ch
        self.tick0 = g.i32(self.pid, g.TICK)
        self.data = {"meta": dict(meta, step=STEP), "grid": {"w": GRID_WIDTH, "h": GRID_HEIGHT, "rows": ["".join(r) for r in rows]},
                     "frames": [], "buildings": [], "building_hp": [], "economy": [], "terrain_layers": []}
        self.last_b = None
        self.last_terrain = None
        self.slice_end()
        self.thread = threading.Thread(target=self._run, daemon=True)
        self.thread.start()

    def _units(self):
        g, out = self.g, []
        for u in g.units(self.pid):
            cell = self.cell.get((u["x"], u["y"]))
            if cell:
                out.append([u["id"], g.UNIT_NAMES.get(u["type"], u["type"]), u["owner"], cell[0], cell[1], u["hp"]])
        return out

    def _run(self):
        g, last = self.g, None
        while not self.stop.is_set():
            try:
                tick = g.i32(self.pid, g.TICK) - self.tick0
                if last is None or tick - last >= STEP:
                    self.data["frames"].append([tick, self._units()])
                    last = tick
            except (OSError, KeyError, IndexError, ValueError):
                pass  # the game going away at the end
            time.sleep(0.004)

    def slice_end(self):
        """Call while the game is paused between slices: buildings and both seats' economy."""
        g = self.g
        tick = g.i32(self.pid, g.TICK) - self.tick0
        t = g.Terrain(self.pid)
        with open(f"/proc/{self.pid}/mem", "rb") as mem:
            mem.seek(g.TMS + g.WALL_OWNER)
            owners = mem.read(g.N_TILES)
        if len(owners) != g.N_TILES:
            raise OSError("short wall-owner layer")
        rows = terrain_rows(g, t, self.cell, owners)
        if rows != self.last_terrain:
            self.data["terrain_layers"].append([tick, rows])
            self.last_terrain = rows
        cells = {}
        for y in range(g.MAP_SIDE):  # every tile a building stands on, so the viewer draws exact footprints
            for i in range(t.row_lo[y], t.row_hi[y]):
                bid = t.building[i]
                if bid > 0:
                    cell = self.cell.get((i - t.row_start[y], y))
                    if cell:
                        cells.setdefault(bid, []).append(cell)
        b, hp = [], []
        for x in g.buildings(self.pid, t, self.names):
            own = sorted(cells.get(x["id"], []), key=lambda c: (c[1], c[0]))
            if not own:
                continue
            runs = []
            for u, v in own:  # [v, first u, last u] per row; a tile is two cells wide
                if runs and runs[-1][0] == v and u <= runs[-1][2] + 2:
                    runs[-1][2] = u + 1
                else:
                    runs.append([v, u, u + 1])
            cu = round(sum(u for u, _ in own) / len(own) + 0.5, 1)
            cv = round(sum(v for _, v in own) / len(own), 1)
            b.append([x["id"], x["type"], x["owner"], cu, cv, runs])
            hp.append([x["id"], x["hp"], x["max_hp"]])
        self.data["building_hp"].append([tick, hp])
        if b != self.last_b:
            self.data["buildings"].append([tick, b])
            self.last_b = b
        econ = {}
        for p in (1, 2):
            st = g.read_state(self.pid, player=p)
            econ[p] = {k: st[k] for k in ("popularity", "population", "housing")}
            econ[p]["tax"] = st["tax"] - 3  # the SDK's scale
            econ[p]["gold"] = st["stock"].get("gold")
            econ[p]["stock"] = {k: v for k, v in st["stock"].items() if v and k != "gold"}
        self.data["economy"].append([tick, econ])

    def finish(self):
        self.stop.set()
        self.thread.join()
        try:
            self.data["frames"].append([self.g.i32(self.pid, self.g.TICK) - self.tick0, self._units()])
            self.slice_end()
        except (OSError, KeyError, IndexError, ValueError):
            pass
        self.out.parent.mkdir(parents=True, exist_ok=True)
        with gzip.open(self.out, "wt") as f:
            json.dump(self.data, f, separators=(",", ":"))
        return self.out
