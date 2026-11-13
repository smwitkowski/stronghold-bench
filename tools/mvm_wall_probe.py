"""Wall-attack probe (droplet host, root): does one attack_wall order bring down a castle2 wall tile?

  python3 tools/mvm_wall_probe.py [--scenario mvm-ltn-v3] [--seed 1] [--stage-tick 2400] [--order-tick 4000]
                                  [--watch 4800] [--no-order]

Seat 2 plays the castle2 bot (its closed stone ring). Seat 1 builds a mercenary post, recruits Arabian swordsmen, at
--stage-tick walks them to a spot 6 tiles outside the castle2 wall tile nearest seat 1's keep, and at --order-tick
orders attack_wall on that tile once (--no-order: the counterfactual, same staging, no order). Every slice it prints,
from the game's memory: the tile's wall bit, height and wall owner, the swordsmen within 3 tiles of it, their task
words (+0x2C0) and total hp. Ends with WALL-PROBE: castle2 wall tiles within 6 tiles of the target at the start and at the end, and whether
the target tile itself fell (soldiers often break the tiles beside the one ordered).
"""
import argparse
import os
import secrets
import struct
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))
import mvm_league as L  # noqa: E402  (puts sdk/ on the path)
import mvm_bots  # noqa: E402


class Probe(mvm_bots.RushBot):
    def __init__(self, player, a):
        super().__init__(player)
        self.a, self.staged, self.ordered, self.target, self.stage = a, False, False, None, None
        self.around0 = self.around_end = None

    def step(self, game):  # the post and the recruits as RushBot, no attacks; staging and the order come from main()
        try:
            state = game.state()
            if not any(b.get("type") == "mercenary_post" for b in state.get("buildings", [])):
                sites = game.find_sites("mercenary_post", limit=1)
                if sites:
                    self.order(game, "build", "mercenary_post", sites[0]["x"], sites[0]["y"])
            else:
                count = min(10, state.get("idle_peasants", 0), state.get("gold", 0) // 80)
                if count:
                    self.order(game, "recruit", "arabian_swordsman", count)
        finally:
            self.turn += 1


class WallLine(mvm_bots.RushBot):
    """Probe defender: one straight stone wall line, 11 tiles long, 10 tiles out from its keep towards the enemy.
    busy=True: it also orders its own spearmen to walk every turn (as castle2 gives orders every turn)."""
    def __init__(self, player, busy=False):
        super().__init__(player)
        self.busy = busy

    def step(self, game):
        try:
            state = game.state()
            keep = next(b for b in state.get("buildings", []) if b.get("type") == "keep")
            if self.turn == 0:
                x = keep["x"] + 10
                self.order(game, "build_wall", x, keep["y"] - 5, x, keep["y"] + 5, "wall")
            elif self.busy:
                ids = [u["id"] for u in state.get("units", []) if u.get("owner") == self.player and u.get("type") == "spearman"]
                if ids:
                    self.order(game, "move", ids, keep["x"] - 4, keep["y"] + (3 if self.turn % 2 else -3))
        finally:
            self.turn += 1


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--scenario", default="mvm-ltn-v3")
    ap.add_argument("--seed", type=int, default=1)
    ap.add_argument("--stage-tick", type=int, default=2400)
    ap.add_argument("--order-tick", type=int, default=4000)
    ap.add_argument("--watch", type=int, default=4800)
    ap.add_argument("--no-order", action="store_true")
    ap.add_argument("--target", help="x,y of the wall tile to attack (default: nearest seat 1's keep)")
    ap.add_argument("--defender", default="castle2", help="castle2, or line (one straight wall line)")
    ap.add_argument("--dump-keep", action="store_true", help="print the map around seat 2's keep, not the target")
    ap.add_argument("--pick", default="keep", help="keep: the wall tile nearest seat 1's keep; army: nearest the soldiers at the order")
    a = ap.parse_args()
    launcher, key = L.DockerLauncher("mvm-league-wallprobe"), secrets.token_hex(16)
    url, tokens, handle = launcher.start(a.scenario, a.seed, key, dict(os.environ, BENCH_MVM_DIAGNOSTICS="1"))  # castle2 needs it
    try:
        with L.PID_LOCK:
            os.environ["BENCH_CONTAINER_ID"] = handle
            import film
            g = film.g
            pid = g.game_pid()
        players = L._players(url, tokens, False)
        bots = {1: Probe(1, a), 2: WallLine(2) if a.defender == "line" else WallLine(2, busy=True) if a.defender == "line-busy"
                else L.make_bot("castle2", 2)}
        tick0 = g.i32(pid, g.TICK)
        fell = None
        for n in range(14401):
            tick = g.i32(pid, g.TICK) - tick0
            t = g.Terrain(pid)
            probe = bots[1]
            mine = [u for u in g.units(pid) if u["owner"] == 1 and g.UNIT_NAMES.get(u["type"]) == "arabian_swordsman"]
            if probe.target is None and tick >= a.stage_tick:
                keep1 = next(b for b in g.buildings(pid, t) if b["owner"] == 1 and b["type"] == "keep")
                from collections import Counter
                classes = Counter(hex(t.logic[i] & 0xF07) for y in range(g.MAP_SIDE) for i in range(t.row_lo[y], t.row_hi[y])
                                  if t.logic[i] & g.L_WALL and g_wall_owner(pid, i) == 2)
                d = bots[2]
                print(f"WALL-CLASSES seat 2 at tick {tick}: {dict(classes)}; castle2 error {getattr(d, 'error', None)!r} "
                      f"accepted {d.accepted} refused {d.refused} effective {d.effective} exec-refused {d.execution_refused}", flush=True)
                walls = [(i - t.row_start[y], y, i) for y in range(g.MAP_SIDE) for i in range(t.row_lo[y], t.row_hi[y])
                         if t.logic[i] & g.L_WALL and not t.logic[i] & (g.L_STAIRS | g.L_BUILDING | 0x2)]  # stockpiles carry 0x100 too
                own2 = [(x, y, i) for x, y, i in walls if g_wall_owner(pid, i) == 2]
                if a.target:
                    tx, ty = map(int, a.target.split(","))
                    probe.target = next(((x, y, i) for x, y, i in own2 if (x, y) == (tx, ty)), None)
                else:
                    probe.target = min(own2, key=lambda w: (w[0] - keep1["x"]) ** 2 + (w[1] - keep1["y"]) ** 2)
                dx = 1 if keep1["x"] > probe.target[0] else -1
                probe.stage = (probe.target[0] + 6 * dx, probe.target[1])
                ids = [u["id"] for u in mine]
                probe.order(players[1], "move", ids, *probe.stage)
                k2 = next(b for b in g.buildings(pid, t) if b["owner"] == 2 and b["type"] == "keep")
                tx, ty = (k2["x"], k2["y"]) if a.dump_keep else probe.target[:2]
                for y in range(ty - (26 if a.dump_keep else 8), ty + (27 if a.dump_keep else 9)):  # W own-seat-2 wall, w other wall, S stairs, B building, u unit, . land
                    row = ""
                    for x in range(tx - (26 if a.dump_keep else 12), tx + (27 if a.dump_keep else 13)):
                        k = t.tile(x, y)
                        if k is None:
                            row += " "; continue
                        lg = t.logic[k]
                        row += ("X" if (x, y) == tuple(probe.target[:2]) else "K" if (x, y) == (k2["x"], k2["y"]) else "S" if lg & g.L_STAIRS else
                                ("W" if g_wall_owner(pid, k) == 2 else "w") if lg & g.L_WALL else
                                "B" if t.building[k] else "u" if t.unit[k] else "~" if not lg & g.L_LAND else
                                "#" if lg & g.L_BLOCKED else ".")
                    print(f"MAP {y:3d} {row}", flush=True)
                bt = t.building[probe.target[2]]
                bname = next((b["type"] for b in g.buildings(pid, t, {**g.BT_NAMES, **g.G2_BT, **g.G4_BT, **g.G5_BT})
                              if b["id"] == bt), None) if bt else None
                print(f"TARGET-TILE logic {t.logic[probe.target[2]]:#x} building {bt} {bname}", flush=True)
                print(f"STAGE tick {tick} target {probe.target[:2]} stage {probe.stage} swordsmen {len(ids)} "
                      f"castle2 walls {len(own2)}", flush=True)
            if probe.target and not probe.ordered and tick >= a.order_tick:
                ids = [u["id"] for u in mine]
                if a.pick == "army" and mine:  # the castle wall tile nearest where the soldiers stand
                    mx = sorted(u["x"] for u in mine)[len(mine) // 2]
                    my = sorted(u["y"] for u in mine)[len(mine) // 2]
                    t2 = g.Terrain(pid)
                    def open_ground(x, y):
                        k = t2.tile(x, y)
                        return k is not None and t2.logic[k] & g.L_LAND and not t2.logic[k] & (g.L_WALL | g.L_BUILDING | g.L_BLOCKED)
                    cands = [(i - t2.row_start[y], y, i) for y in range(g.MAP_SIDE) for i in range(t2.row_lo[y], t2.row_hi[y])
                             if t2.logic[i] & g.L_WALL and not t2.logic[i] & (g.L_STAIRS | g.L_BUILDING | 0x2) and g_wall_owner(pid, i) == 2
                             and any(open_ground(i - t2.row_start[y] + dx, y + dy) for dx, dy in ((1, 0), (-1, 0), (0, 1), (0, -1)))]
                    probe.target = min(cands, key=lambda w: (w[0] - mx) ** 2 + (w[1] - my) ** 2)
                    print(f"PICK army at ({mx},{my}) -> wall {probe.target[:2]}", flush=True)
                if not a.no_order:
                    probe.order(players[1], "attack_wall", ids, *probe.target[:2])
                probe.ordered = tick
                print(f"ORDER tick {tick} {'attack_wall' if not a.no_order else 'none (counterfactual)'} "
                      f"{probe.target[:2]} with {len(ids)}", flush=True)
            if probe.target:
                i = probe.target[2]
                wall = bool(t.logic[i] & g.L_WALL)
                near = [u for u in mine if abs(u["x"] - probe.target[0]) <= 3 and abs(u["y"] - probe.target[1]) <= 3]
                tasks = sorted({unit_task(pid, u["id"]) for u in near})
                tx, ty = probe.target[:2]
                around = sum(1 for y in range(ty - 6, ty + 7) for x in range(tx - 6, tx + 7)
                             if (k := t.tile(x, y)) is not None and t.logic[k] & g.L_WALL and not t.logic[k] & (g.L_BUILDING | 0x2)
                             and g_wall_owner(pid, k) == 2)
                if probe.around0 is None:
                    probe.around0 = around
                print(f"tick {tick} around {around} wall {int(wall)} height {t.height[i]} owner {g_wall_owner(pid, i)} near {len(near)} "
                      f"tasks {tasks} hp {sum(u['hp'] for u in mine)} n {len(mine)}", flush=True)
                probe.around_end = around
                if probe.ordered and not wall and fell is None:
                    fell = tick
                if probe.ordered is not False and tick - probe.ordered >= a.watch:
                    break
            for p, bot in bots.items():
                bot.step(players[p])
            result = L._end(players)
            for p, bot in bots.items():
                bot.resolved(result[p])
            if result[1].get("match_over"):
                break
        print(f"WALL-PROBE castle2 wall tiles within 6: {probe.around0} -> {probe.around_end}; target "
              f"{'fell at tick %d' % fell if fell is not None else 'stood'} "
              f"{probe.target[:2] if probe.target else None} order {'none' if a.no_order else 'attack_wall'}", flush=True)
    finally:
        launcher.stop(handle)


def g_wall_owner(pid, i):
    import real_game as g
    with open(f"/proc/{pid}/mem", "rb") as mem:
        mem.seek(g.TMS + g.WALL_OWNER + i)
        return (mem.read(1)[0] & 7) + 1


def unit_task(pid, uid):
    import real_game as g
    with open(f"/proc/{pid}/mem", "rb") as mem:
        mem.seek(g.UNITS + uid * g.UNIT_SIZE + 0x2C0)
        return struct.unpack("<H", mem.read(2))[0]


if __name__ == "__main__":
    main()
