"""Film mode: one real-task run with every frame drawn, recorded to MP4, camera kept on the action. Opt-in only:
scored runs, the bridge and the task files never use it. Run on the droplet as root, from the repo root:

  python3 tools/film.py run POLICY [--task T] --out F.mp4   filmed run of oracle|naive|nop; prints real_smoke's RUN line
                                                            (replay: the logged commands of $BENCH_REPLAY, e.g. an agent run)
  python3 tools/film.py compare LOG REC [LOG REC..]          replayed runs equal the logged runs they replay
  python3 tools/film.py camtest                             a host-side write of the view position moves the camera
  python3 tools/film.py job JOB_DIR --out DIR               film every trial of a Harbor job (replays) and compare them

The run is tools/real_smoke.play (same sidecar, solution script, run-out and scoring) with BENCH_DRAW_EVERY=1, plus
the host's ffmpeg recording Xvfb :99 at 10 fps (nsenter into the game container's network namespace reaches the X
server's abstract socket, and into its IPC namespace for MIT-SHM) and a thread that pans the view toward the enemy
director (fights, then where orders point, then marching soldiers, then the lord). Camera moves are plain writes to the game's view position from outside the game, so
the RUN line's month-record sha must equal an unfilmed `real_smoke.py run` of the same policy.
"""
import argparse
import os
import subprocess
import sys
import threading
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import real_smoke as rs  # noqa: E402
g = rs.g

# ViewportRenderState (OpenSHC DAT_ViewportRenderState). focusOnTile (0x4E5E20) finds the tile in the screen grid
# (+0x4E5E0: rows of 200/201 ints alternating, 400 rows, from a start index set by the map size at 0x1FE7AA4) and
# sets viewX = (col - [+0xAC]) * 32, viewY = (row - [+0xB0]) * 8, which centres that tile.
VRS = 0x021AEBD8
VIEW_X, VIEW_Y, HALF_COLS, HALF_ROWS = VRS + 0x78, VRS + 0x7C, VRS + 0xAC, VRS + 0xB0
GRID = VRS + 0x4E5E0
MAP_SIZE = 0x1FE7AA4
GRID_START = {0: 8, 6: 0x13A18, 4: 0x27428, 2: 0x3AE38}
ROWS = 0x02337300  # tile = rowStart[y] + x (12-byte rows)


class Camera:
    def __init__(self, pid):
        import struct
        self.pid = pid
        start = GRID_START.get(g.i32(pid, MAP_SIZE), 8)
        with open(f"/proc/{pid}/mem", "rb") as mem:
            mem.seek(GRID + 4 * start)
            grid = struct.unpack(f"<{80200}i", mem.read(4 * 80200))
            mem.seek(ROWS)
            rows = mem.read(12 * 400)
        self.row_start = [struct.unpack_from("<i", rows, 12 * y)[0] for y in range(400)]
        self.where, i = {}, 0
        for r in range(400):  # same walk as focusOnTile
            for c in range(200 + (r % 2)):
                self.where.setdefault(grid[i], (r, c))
                i += 1

    def view_for(self, x, y):
        r, c = self.where[self.row_start[y] + x]
        return (c - g.i32(self.pid, HALF_COLS)) * 32, (r - g.i32(self.pid, HALF_ROWS)) * 8

    def view(self):
        return g.i32(self.pid, VIEW_X), g.i32(self.pid, VIEW_Y)

    def set_view(self, vx, vy):
        g.write_i32(self.pid, VIEW_X, int(vx))
        g.write_i32(self.pid, VIEW_Y, int(vy))


class Director:
    """Picks what the camera shows, highest priority first: a fight (units losing health), a place the replayed orders
    just pointed at (a new building, a march or attack target), own soldiers on the move, else the lord. Shots are timed
    in real seconds of video: each lasts at least MIN_SHOT, only a fight may cut in sooner (after MIN_CUT), and a shot
    ends HOLD seconds after its subject was last seen."""
    HOLD = {"fight": 5.0, "order": 3.0, "march": 4.0, "home": 0.0}
    RANK = {"fight": 3, "order": 2, "march": 1, "home": 0}
    MIN_SHOT, MIN_CUT = 4.0, 2.0

    def __init__(self, seat=1):
        self.seat = seat  # whose soldiers and lord the camera follows when no fight or order calls it away
        self.hp, self.pos, self.orders = {}, {}, []
        self.kind, self.where, self.start, self.seen_at = None, None, 0.0, 0.0

    def order(self, tick, cmd, args, live):
        """A replayed order: where it points, if anywhere."""
        where = None
        if cmd == "build" or (cmd == "move" and "x" in args):
            where = (args["x"], args["y"])
        elif cmd == "attack":
            t = next((u for u in live if u["id"] == args.get("target_id")), None)
            where = (t["x"], t["y"]) if t else None
        if where:
            self.orders.append(where)

    def pick(self, now, live):
        soldiers = [u for u in live if u["type"] in g.UNIT_NAMES]
        hurt = [u for u in soldiers if u["id"] in self.hp and u["hp"] < self.hp[u["id"]]]
        movers = [u for u in soldiers if u["owner"] == self.seat and u["type"] != g.UNIT_TYPE["lord"] and u["id"] in self.pos
                  and abs(u["x"] - self.pos[u["id"]][0]) + abs(u["y"] - self.pos[u["id"]][1]) >= 2]
        self.hp = {u["id"]: u["hp"] for u in soldiers}
        self.pos = {u["id"]: (u["x"], u["y"]) for u in soldiers}
        lord = next((u for u in soldiers if u["owner"] == self.seat and u["type"] == g.UNIT_TYPE["lord"]), None)
        mid = lambda us: (sorted(u["x"] for u in us)[len(us) // 2], sorted(u["y"] for u in us)[len(us) // 2])  # noqa: E731
        seen = {}
        if len(hurt) >= 2:
            seen["fight"] = mid(hurt)
        if self.orders:
            seen["order"] = self.orders[-1]
            self.orders.clear()
        if len(movers) >= 3:
            seen["march"] = mid(movers)
        if lord:
            seen["home"] = (lord["x"], lord["y"])
        if self.kind in seen:  # the current subject is still there: follow it
            self.where, self.seen_at = seen[self.kind], now
        age, alive = now - self.start, self.kind and now - self.seen_at <= self.HOLD[self.kind]
        for kind in sorted(seen, key=self.RANK.get, reverse=True):
            if kind == self.kind:
                break
            higher = self.kind is None or self.RANK[kind] > self.RANK[self.kind]
            if (not alive and age >= self.MIN_SHOT) or (kind == "fight" and higher and age >= self.MIN_CUT):
                self.kind, self.where, self.start, self.seen_at = kind, seen[kind], now, now
                break
        return self.where


class Film:
    def __init__(self, out, camera=True, follow=False, seat=1):
        self.out, self.stop, self.camera, self.follow = out, threading.Event(), camera and not follow, follow
        self.director, self.pending = Director(seat), []

    def start(self):
        self.pid = g.game_pid()
        self.cam = Camera(self.pid)
        self.rec = subprocess.Popen(
            ["nsenter", "-t", str(self.pid), "-n", "-i", "ffmpeg", "-loglevel", "error", "-y", "-f", "x11grab",
             "-framerate", "10", "-video_size", "1024x768", "-i", ":99", "-c:v", "libx264", "-preset", "veryfast",
             "-crf", "30", "-pix_fmt", "yuv420p", "-movflags", "+faststart", "-threads", "1", self.out],
            stdin=subprocess.PIPE)
        self.t0, self.clock = time.time(), []
        threading.Thread(target=self._clock, daemon=True).start()
        self.thread = threading.Thread(target=self._pan, daemon=True)
        if self.camera:
            self.thread.start()

    def _clock(self):  # (seconds into the video, game tick) every 0.25 s, so a viewer can sync the video to the logs
        while not self.stop.is_set():
            try:
                self.clock.append((round(time.time() - self.t0, 2), g.i32(self.pid, g.TICK)))
            except OSError:
                pass
            time.sleep(0.25)

    def _pan(self):
        last, target, shot = None, None, None
        while not self.stop.is_set():
            try:
                tick = g.i32(self.pid, g.TICK)
                if tick != last:
                    live = g.units(self.pid)
                    for cmd, args in self.pending[:]:
                        self.director.order(tick, cmd, args, live)
                    self.pending.clear()
                    p = self.director.pick(time.time(), live)
                    if p:
                        want = self.cam.view_for(*p)
                        if self.director.start != shot:  # a new shot: aim at it
                            target, shot = want, self.director.start
                        elif abs(want[0] - target[0]) > 200 or abs(want[1] - target[1]) > 150:  # same shot: only big shifts
                            target = (target[0] + (want[0] - target[0]) * 0.3, target[1] + (want[1] - target[1]) * 0.3)
                    last = tick
                if target:
                    vx, vy = self.cam.view()
                    if abs(target[0] - vx) > 1200 or abs(target[1] - vy) > 900:  # far away: cut, do not sweep the map
                        self.cam.set_view(*target)
                    else:
                        self.cam.set_view(vx + (target[0] - vx) * 0.08, vy + (target[1] - vy) * 0.08)
            except (OSError, KeyError, IndexError):
                pass  # game going away at the end of the run
            time.sleep(0.1)

    def note(self, cmd, args):
        """Called with every replayed order, so the director can look where it points. With --follow-look the view
        instead jumps to each replayed look(x, y): the film shows what a parity agent had on screen."""
        if self.follow:
            if cmd == "look":
                self.cam.set_view(*self.cam.view_for(args["x"], args["y"]))
            return
        self.pending.append((cmd, args))

    def finish(self):
        self.stop.set()
        if self.camera:
            self.thread.join()
        self.rec.communicate(b"q")  # ffmpeg finalises the file (faststart rewrite) on q

    def save_clock(self, slow):
        import json
        Path(self.out + ".ticks.json").write_text(json.dumps([(round(t * slow, 2), k) for t, k in self.clock]))


def cmd_run(a):
    if a.draw_every:
        os.environ["BENCH_DRAW_EVERY"] = str(a.draw_every)
    else:  # the bridge's own rate: the game draws only around its pauses (every check_every ticks), as in scored runs
        os.environ.pop("BENCH_DRAW_EVERY", None)
    os.environ.setdefault("BENCH_SIDE", f"film-{a.policy}")
    rs.SIDE = os.environ["BENCH_SIDE"]
    film = Film(a.out, camera=not a.no_camera, follow=a.follow_look)
    fresh, finish = rs.fresh_bridge, rs.finish_run

    def fresh_bridge(*args, **kw):
        sdk = fresh(*args, **kw)
        film.start()
        call = sdk._call

        def noted(cmd, **kw2):  # replayed orders tell the camera where to look
            film.note(cmd, kw2)
            return call(cmd, **kw2)
        sdk._call = noted
        if a.view:  # one fixed view, written while the loaded match is still paused before its first tick
            film.cam.set_view(*film.cam.view_for(*map(int, a.view.split(","))))
        return sdk

    def finish_run(*args, **kw):
        finish(*args, **kw)  # the run-out with no commands is filmed too
        film.finish()
        if a.slow > 1:  # slow motion after the fact (the run itself is untouched)
            tmp = a.out + ".tmp.mp4"
            subprocess.run(["ffmpeg", "-loglevel", "error", "-y", "-i", a.out, "-vf", f"setpts={a.slow}*PTS", "-r", "10",
                            "-c:v", "libx264", "-preset", "veryfast", "-crf", "30", "-pix_fmt", "yuv420p",
                            "-movflags", "+faststart", tmp], check=True)
            os.replace(tmp, a.out)
        film.save_clock(max(a.slow, 1))
    rs.fresh_bridge, rs.finish_run = fresh_bridge, finish_run
    rs.cmd_run(argparse.Namespace(task=a.task, policy=a.policy, seed=None, out=a.records))


def records_sha(months):
    """Fingerprint of month records without the log-chain fields (seq counts commands, and a replay skips the commands
    the bridge refused)."""
    import hashlib
    import json
    blob = json.dumps([{k: v for k, v in m.items() if k not in ("prev", "mac", "seq")} for m in months], sort_keys=True)
    return hashlib.sha256(blob.encode()).hexdigest()[:16]


def cmd_compare(a):
    """A replayed (filmed) run equals the logged run it replays: same match_end result and tick, same month records."""
    import json
    ok = 0
    for log, records in zip(a.logs[::2], a.logs[1::2]):
        ev = [json.loads(line) for line in open(log)]
        orig = [e for e in ev if e["kind"] == "event" and e["type"] == "month_end"]
        end = next(((e["result"], e["tick"]) for e in ev if e["kind"] == "event" and e["type"] == "match_end"), None)
        rep = json.load(open(records))
        newer = set(rep[0]) - set(orig[0]) if orig and rep else set()  # fields the bridge added after the logged run
        rep = [{k: v for k, v in m.items() if k not in newer} for m in rep]
        rep_end = next(((e["result"], e["tick"]) for e in json.load(open(records + ".events"))
                        if e["type"] == "match_end"), None) if Path(records + ".events").exists() else None
        same = records_sha(orig) == records_sha(rep) and end == rep_end
        ok += same
        print(f"{log}: harbor {records_sha(orig)} end {end} | replay {records_sha(rep)} end {rep_end} -> {'same' if same else 'DIFFERS'}"
              + (f" (newer fields not compared: {sorted(newer)})" if newer else ""))
    n = len(a.logs) // 2
    print(f"REPLAY-SAME {'PASS' if ok == n else 'FAIL'} {ok}/{n}")
    sys.exit(0 if ok == n else 1)


# Film settings for tasks whose game changes when drawn more or when the view moves (see --draw-every, --no-camera).
QUIET_FILM = {"campaign-1": ["--draw-every", "0", "--no-camera", "--view", "186,150", "--slow", "2.5"]}


def cmd_job(a):
    """Film every trial of a Harbor job: replay its signed log with the recorder on, then check the replay equals the
    trial. Writes OUT/<trial>.mp4 and OUT/compare.log; the trials themselves are untouched."""
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    pairs = []
    for trial in sorted(Path(a.job).glob("*/*__*")):
        log = trial / "artifacts/var/lib/bench/log.jsonl"
        if not log.exists():
            print(f"{trial.name}: no log, skipped", flush=True)
            continue
        import json  # the start record names the scenario; a copied task dir (e.g. climb's campaign-1-r3) does not
        task, rec = json.loads(log.open().readline())["scenario"], out / f"{trial.name}.json"
        env = {**os.environ, "BENCH_REPLAY": str(log), "BENCH_SIDE": f"film-{trial.name.lower()}"}
        r = subprocess.run([sys.executable, __file__, "run", "replay", "--task", task, "--out", str(out / f"{trial.name}.mp4"),
                            "--records", str(rec), *QUIET_FILM.get(task, [])], env=env, capture_output=True, text=True)
        print(f"{trial.name}: {r.stdout.strip().splitlines()[-1] if r.returncode == 0 else 'FAILED ' + r.stderr[-300:]}",
              flush=True)
        if r.returncode == 0:
            pairs += [str(log), str(rec)]
    if pairs:
        with open(out / "compare.log", "w") as f:
            r = subprocess.run([sys.executable, __file__, "compare", *pairs], stdout=f, stderr=subprocess.STDOUT)
        print((out / "compare.log").read_text().splitlines()[-1])
        sys.exit(r.returncode)


def changed(p, q):
    """Fraction of pixels that differ between two screenshots in the sidecar."""
    r = subprocess.run(["docker", "exec", rs.SIDE, "compare", "-metric", "AE", p, q, "null:"],
                       capture_output=True, text=True)
    return float(r.stderr.split()[0]) / (1024 * 768)


def cmd_camtest(a):
    """Control: 20 ticks without a move change few pixels. Then the view is written to a tile 60 tiles from the
    keep, 20 ticks run, and most pixels change; the view reads back as written (the game did not undo it)."""
    os.environ["BENCH_DRAW_EVERY"] = "1"
    rs.SIDE = os.environ.get("BENCH_SIDE", "film-cam")
    sdk = rs.fresh_bridge(rs.SIEGE_TASK)  # the siege scenario is named like its task
    pid = g.game_pid()
    cam = Camera(pid)
    shots = []
    for i, move in enumerate((False, False, True)):
        if move:
            lord = next(u for u in g.units(pid) if u["type"] == g.UNIT_TYPE["lord"] and u["owner"] == 1)
            want = cam.view_for(lord["x"] + 60, lord["y"])
            before = cam.view()
            cam.set_view(*want)
        sdk.advance(20)
        rs.in_side("import", "-window", "root", f"/tmp/cam{i}.png")
        shots.append(f"/tmp/cam{i}.png")
    control, moved, got = changed(shots[0], shots[1]), changed(shots[1], shots[2]), cam.view()
    subprocess.run(["docker", "cp", f"{rs.SIDE}:/tmp/cam2.png", a.out], check=True)
    subprocess.run(["docker", "cp", f"{rs.SIDE}:/tmp/cam1.png", a.out.replace(".png", "-before.png")], check=True)
    subprocess.run(["docker", "rm", "-f", rs.SIDE], capture_output=True)
    ok = control < 0.2 and moved > 0.5 and got == want
    print(f"CAMERA {'PASS' if ok else 'FAIL'} control changed {control:.2f}, after move {moved:.2f}; "
          f"view {before} -> wrote {want} read {got} -> {a.out}")
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    sub = p.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run")
    r.add_argument("policy", choices=["oracle", "naive", "nop", "replay"])
    r.add_argument("--task", default=rs.SIEGE_TASK)
    r.add_argument("--out", required=True)
    r.add_argument("--draw-every", type=int, default=1, help="1 = every frame (default); 0 = the bridge's rate. Full "
                   "drawing changes campaign-1's game (its clock and popularity drift from month 5), so campaign films use 0")
    r.add_argument("--no-camera", action="store_true", help="no camera tracking: moving the view during campaign-1 "
                   "changes its game (popularity from month 5), so its film keeps one view")
    r.add_argument("--follow-look", action="store_true", help="parity replays: the view follows the agent's look() "
                   "calls instead of the director (replay with BENCH_NO_CHARGE=1, as the log holds the charged ticks)")
    r.add_argument("--view", help="X,Y: with --no-camera, centre this tile once before the first tick")
    r.add_argument("--slow", type=float, default=1, help="slow the finished video down by this factor")
    r.add_argument("--records", help="write the month records (JSON) here, and the run's events to RECORDS.events")
    cp = sub.add_parser("compare")
    cp.add_argument("logs", nargs="+", help="pairs: HARBOR_LOG.jsonl REPLAY_RECORDS.json")
    c = sub.add_parser("camtest")
    c.add_argument("--out", default="/root/film/camtest.png")
    j = sub.add_parser("job")
    j.add_argument("job", help="a Harbor job directory, e.g. /root/jobs/bm-ds-trail-1")
    j.add_argument("--out", required=True, help="directory for one MP4 per trial and compare.log")
    a = p.parse_args()
    {"run": cmd_run, "camtest": cmd_camtest, "compare": cmd_compare, "job": cmd_job}[a.cmd](a)
