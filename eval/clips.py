"""Highlight clips: short real-engine videos of a match's top highlights, filmed from a replay of its signed log.

  python -m eval.clips plan EPISODE --match STEM [--replay ROWS] [--key-file F]   which clips a film would take (offline)
  python -m eval.clips film EPISODE --match STEM --out DIR [--replay ROWS] [--key-file F]
      on the game host, as root, beside the bridge image, holding the bench lock

Highlights come from eval.replay_viewer.highlights on the match's replay rows (ROWS: a *.replay.jsonl, else the episode's
own capture or telemetry beside it, else the episode alone). Each file is read once and the rows checked are the rows
used. Rows must be consistent with this episode: same scenario, seed and slice length, and one frame per signed slice
with the signed tick and fingerprint (telemetry: the episode's seat-1 orders per slice instead). That is a consistency
check against mix-ups, not proof of identity: copied fingerprints or orders with other camera targets would pass. A
capture beside the episode is used only when it passes the same check (else the next source); unit and building
snapshots must be on every frame or none. `film`
replays the log in a fresh container with every frame drawn, writes the game's view position before each clip's first
slice so the highlight's tile sits mid-screen, and records the container's Xvfb with the host's ffmpeg (nsenter into
the game's network and IPC namespaces: the X server's abstract socket and MIT-SHM). Camera writes and drawing leave a
skirmish unchanged; every film proves it again: after the last slice the filmed replay must be REPLAY-SAME against the
log, else no manifest is written and the exit is 1. Paused stretches between slices are cut and the drawn game (~80-100
ticks/s, whatever its speed setting) is slowed to TPS ticks/s from a 60 fps grab.

STEM is the public name of the match (the replay page's file stem: lowercase letters, digits, single hyphens). Every
output is named from it, the highlight kind and slice: <stem>-<kind>-s<slice>.clip.<ext> and <stem>.clips.json, which
.gitignore covers; `film` refuses an output directory inside a checkout of this repository, and one already holding any
of the stem's published names unless --replace is given (then the old manifest goes first, the new one last).
Destination checks assume no other writer renames the destination during a run. The log key is read from a
private file (mode 0600) or a file descriptor (/dev/fd/N), never from the command line. Without one the original log
is compared on its records only and the verdict says so. Clips are gameplay footage: publish only the media files and
the manifest, never the output directory itself.
"""
import argparse
import json
import os
import re
import stat
import subprocess
import sys
import threading
import time
from pathlib import Path
from tempfile import TemporaryDirectory

from bridge.commands import SPECS

from .replay import _READ_ONLY_CMDS, UNAUTHENTICATED, _episode, _play_slices, compare, protocol
from .replay_viewer import _SCENARIOS, FINGERPRINT, _load, from_capture, from_episode, from_telemetry, highlights
from .verify import read_log

FORMAT = 1
KINDS = ("lord_kill", "breach", "lord_damage", "siege")  # priority order when picking the top clips
LEAD, TAIL = 220, 60  # ticks filmed before and after a highlight's slice end: its whole slice and a little after
SECONDS = 5.0  # clip length: the end of the window, or around the largest scene change for kinds in PEAK
PEAK = ("breach",)  # a gate or wall falls somewhere inside its slice; a lord kill ends its slice (and the match)
TPS = 40  # playback rate of a clip in game ticks per second, about the game's own speed 40
GRAB_FPS = 60  # the drawn game runs ~80-100 ticks/s whatever its speed setting, so grab fast and slow it down after
REGION = "1024x576+0,0"  # 16:9 of the map, above the bottom panel and the advisor portrait
SPEED = 40  # the container's game speed; under the bridge's tick cap it does not throttle a replay
VRS = 0x021AEBD8  # ViewportRenderState: view position +0x78/+0x7C (screen px), half view size in cells +0xAC/+0xB0

# Public names. A manifest and a replay page derive every file name from these, never from free text.
STEM = re.compile(r"[a-z0-9]+(?:-[a-z0-9]+)*")
MEDIA = {"mp4": "video/mp4", "webm": "video/webm", "webp": "image/webp"}  # clip formats, preferred first
POSTERS = ("png", "jpg")
VERDICTS = {"REPLAY-SAME": True, UNAUTHENTICATED: False}  # a film's verdict -> was the original log authenticated
LABEL = re.compile(r"[A-Za-z0-9 .,:;()%+_-]{1,160}")
CODEC = re.compile(r"[a-z0-9]{1,16}")
REGION_SHAPE = re.compile(r"[1-9][0-9]{1,4}x[1-9][0-9]{1,4}\+[0-9]{1,5},[0-9]{1,5}")


def public_stem(text, what="match"):
    if not isinstance(text, str) or len(text) > 120 or not STEM.fullmatch(text):
        raise ValueError(f"{what} must be a public stem (lowercase letters, digits, single hyphens), got {text!r}")
    return text


def _count(value, what):
    if type(value) is not int or value < 0:
        raise ValueError(f"{what} must be a non-negative integer, got {value!r}")
    return value


def clip_id(match, kind, slice_):
    if kind not in KINDS:
        raise ValueError(f"unknown highlight kind {kind!r}")
    return f"{public_stem(match)}-{kind.replace('_', '-')}-s{_count(slice_, 'slice')}"


def clip_file(match, kind, slice_, ext):
    """The one file name a clip's media, poster or raw recording may have."""
    if ext not in (*MEDIA, *POSTERS, "mkv"):
        raise ValueError(f"clip extension {ext!r} is not allowed")
    return f"{clip_id(match, kind, slice_)}.clip.{ext}"


def read_key(path):
    """A log key from a private file (mode 0600, no group or other access) or a descriptor such as /dev/fd/3."""
    info = os.stat(path)
    if stat.S_ISREG(info.st_mode) and info.st_mode & 0o077:
        raise ValueError(f"key file {path} must be private (chmod 600)")
    key = Path(path).read_bytes().rstrip(b"\r\n")
    if not key:
        raise ValueError(f"key file {path} is empty")
    return key


def _slice_ticks(start):
    return start["scenario"].get("mvm", start["scenario"]).get("slice_ticks", 200)


# ---- plan (offline)

def match_rows(episode, entries, start, slices, *, key=None, replay=None):
    """Replay rows for an episode (its log already read as ENTRIES): ROWS if given, else its capture or telemetry
    beside it (as replay_viewer.build pairs them), else the episode alone. Each file is read once; the rows checked
    are the rows projected."""
    if replay:
        raw = read_log(replay)
        check_pairing(raw, start, slices)
        return _load(raw)
    episode = Path(episode)
    stem = episode.name.removesuffix(".jsonl").removesuffix(".episode")
    capture, telemetry = episode.with_name(f"{stem}.replay.jsonl"), episode.with_name(f"{stem}.jsonl")
    if capture.exists():
        # clips take a capture only when it reads, pairs and projects as complete and matched, as explicit rows do (the
        # viewer shows partial ones); an empty, truncated, dropped, unmatched or malformed one falls back to a complete
        # source rather than stopping the plan
        try:
            raw = read_log(capture)
            check_pairing(raw, start, slices)
            return from_capture(capture, episode, key=key, rows=entries, capture=raw)
        except ValueError:
            pass
    if telemetry != episode and telemetry.exists():
        raw = read_log(telemetry)
        check_telemetry(raw, entries, telemetry.name)
        return from_telemetry(telemetry, episode, key=key, rows=entries, telemetry=raw)
    return from_episode(episode, key=key, rows=entries)


def check_pairing(rows, start, slices):
    """Refuse replay rows, as read from their file (before any projection drops a row or field), that are inconsistent
    with this episode: scenario, seed and slice length (required) must agree, and the rows must hold exactly one
    `frame` row per signed slice, each with the signed tick and the signed fingerprint (exactly: a 64-hex string).
    Dropped and capture_end rows count as missing. A consistency check: it does not authenticate camera targets."""
    if not rows:
        raise ValueError("replay rows are empty")
    header, frames = rows[0], rows[1:]
    if not isinstance(header, dict) or header.get("kind") != "header":
        raise ValueError("replay rows must start with a header")
    if header.get("scenario") != start["scenario_name"] or type(header.get("seed")) is not int or header["seed"] != start["seed"]:
        raise ValueError(f"replay rows are {header.get('scenario')!r} seed {header.get('seed')!r}, "
                         f"the episode is {start['scenario_name']!r} seed {start['seed']!r}")
    if type(header.get("slice_ticks")) is not int or header["slice_ticks"] != _slice_ticks(start):
        raise ValueError("replay rows have another slice length than the episode")
    signed, seen = {s["slice"]: s for s in slices}, set()
    for frame in frames:
        number = frame.get("slice") if isinstance(frame, dict) and frame.get("kind") == "frame" else None
        if type(number) is not int or number in seen or number not in signed:
            raise ValueError(f"replay rows hold slice {number!r} twice or outside the episode")
        seen.add(number)
        fingerprint = frame.get("fingerprint")
        if (type(frame.get("tick")) is not int or frame["tick"] != signed[number].get("tick") or not isinstance(fingerprint, str)
                or not FINGERPRINT.fullmatch(fingerprint) or fingerprint != signed[number].get("fingerprint")):
            raise ValueError(f"replay rows slice {number} does not match the episode's (tick or fingerprint)")
    if seen != set(signed):
        raise ValueError("replay rows do not cover every signed slice")
    check_snapshots(frames)


def check_snapshots(frames):
    """Highlights diff each frame's unit and building lists against the last known ones, so a list must be on every
    frame or on none: a null or absent list between two known ones would diff slices apart as one."""
    for field in ("units", "buildings"):
        if len({isinstance(f.get(field), list) for f in frames}) > 1:
            raise ValueError(f"replay rows have {field} on some slices only")


def check_telemetry(rows, entries, name="telemetry"):
    """sh-q17 telemetry (ROWS, read from file NAME) has no fingerprint, so it is taken as this episode's only when it
    lists every signed slice exactly once, in signed order (projection replays it in file order), with its units, b2 and walls2 lists (an absent list is not an empty one), any
    tick it gives is the signed tick, and each slice's issued orders are
    the episode's seat-1 orders, in order, argument by argument (telemetry lists them positionally in the command's
    parameter order, the log by name; sh-q17's driver wrote id lists of 6 or more as "<n>ids:<first 3>.."). A
    consistency check: abbreviated orders cannot prove the camera targets are the episode's."""
    brief = lambda v: f"{len(v)}ids:{v[:3]}.." if isinstance(v, list) and len(v) >= 6 else v  # noqa: E731

    def positional(cmd, args):
        values = [args.get(p) for p in SPECS.get(cmd, {}).get("properties", {})]
        while values and values[-1] is None:
            values.pop()
        return [brief(v) for v in values]

    signed, orders = {e["slice"]: e.get("tick") for e in entries if e.get("kind") == "slice"}, {}
    for e in entries:
        if e.get("kind") == "input" and e.get("player") == 1 and e.get("cmd") not in _READ_ONLY_CMDS and e.get("cmd") != "end_turn":
            orders.setdefault(e.get("slice"), []).append([e.get("cmd"), positional(e.get("cmd"), e.get("args") or {})])
    rows = [r for r in rows if isinstance(r, dict) and "slice" in r]
    if any(type(r["slice"]) is not int for r in rows) or [r["slice"] for r in rows] != list(signed):  # True == 1, 1.0 == 1
        raise ValueError(f"telemetry {name} does not list this episode's slices once each, in order")
    for r in rows:
        if any(not isinstance(r.get(field), list) for field in ("units", "b2", "walls2")):  # absent is not empty
            raise ValueError(f"telemetry {name} slice {r['slice']}: units, b2 and walls2 must each be a list")
        if r.get("tick") is not None and (type(r["tick"]) is not int or r["tick"] != signed[r["slice"]]):
            raise ValueError(f"telemetry {name} slice {r['slice']}: tick {r['tick']!r} is not the signed tick")
        issued = r.get("issued")
        if not isinstance(issued, list) or not all(isinstance(i, list) and len(i) == 3 and isinstance(i[1], list) for i in issued) or \
                [[i[0], [brief(v) for v in i[1]]] for i in issued] != orders.get(r["slice"], []):
            raise ValueError(f"telemetry {name} slice {r['slice']}: its orders are not this episode's")


def plan(marks, *, end_tick, match, kinds=KINDS, top=3, lead=LEAD, tail=TAIL):
    """Up to `top` clips, best kind first: one camera can film one place at a time, so a highlight whose window overlaps
    a chosen one is skipped. Returned in match order."""
    chosen = []
    for h in sorted((h for h in marks if h["kind"] in kinds and h.get("x") is not None and h.get("tick") is not None),
                    key=lambda h: (kinds.index(h["kind"]), h["slice"])):
        window = (max(0, h["tick"] - lead), min(end_tick, h["tick"] + tail))
        if len(chosen) < top and all(window[1] <= c["from_tick"] or window[0] >= c["to_tick"] for c in chosen):
            chosen.append({"id": clip_id(match, h["kind"], h["slice"]), "kind": h["kind"], "label": h["label"],
                           "slice": h["slice"], "tick": h["tick"], "x": h["x"], "y": h["y"],
                           "players": list(h.get("players") or []), "from_tick": window[0], "to_tick": window[1]})
    return sorted(chosen, key=lambda c: c["from_tick"])


def paired(episode, *, key=None, replay=None):
    """(entries, start, slices, highlights) of an episode, the highlights from replay rows checked against it. After
    projection the rows must still hold one frame per signed slice, in order, with the signed tick: highlights diff
    consecutive frames, so a gap would merge two slices into one."""
    entries, start, slices = _episode(episode, key)
    rows = match_rows(episode, entries, start, slices, key=key, replay=replay)
    if [(f.get("slice"), f.get("tick")) for f in rows[1:]] != [(s["slice"], s.get("tick")) for s in slices]:
        raise ValueError("replay rows do not hold one frame per signed slice after projection")
    check_snapshots(rows[1:])
    return entries, start, slices, highlights(rows)


def plan_episode(episode, *, match, key=None, replay=None, **kw):
    _, _, slices, marks = paired(episode, key=key, replay=replay)
    return plan(marks, end_tick=slices[-1]["tick"], match=public_stem(match), **kw)


def _identity(h):
    return h["kind"], h["slice"], h["tick"], h["x"], h["y"], tuple(sorted(h.get("players") or []))


def check_clips(clips, match, slices, marks):
    """Clips as `film` will use them: every field typed, every clip one of this match's highlights (kind, slice, tick,
    target tile and players) on a signed slice. Returns new dicts holding only the known fields."""
    signed, out = {s["slice"]: s for s in slices}, []
    known = {_identity(h): h["label"] for h in marks if h.get("x") is not None}
    for c in clips:
        if not isinstance(c, dict):
            raise ValueError("a clip must be an object")
        kind, number = c.get("kind"), _count(c.get("slice"), "clip slice")
        clean = {"id": clip_id(match, kind, number), "kind": kind, "slice": number}
        if c.get("id") not in (None, clean["id"]):
            raise ValueError(f"clip id {c.get('id')!r} is not {clean['id']!r}")
        for field in ("tick", "x", "y", "from_tick", "to_tick"):
            clean[field] = _count(c.get(field), f"clip {clean['id']} {field}")
        players = c.get("players", [])
        if not isinstance(players, list) or any(p not in (1, 2) or type(p) is not int for p in players):
            raise ValueError(f"clip {clean['id']}: players must be seats 1 or 2")
        clean["players"] = sorted(players)
        if number not in signed or signed[number].get("tick") != clean["tick"]:
            raise ValueError(f"clip {clean['id']} is not on a signed slice of this match")
        if _identity(clean) not in known:
            raise ValueError(f"clip {clean['id']} is not one of this match's highlights")
        clean["label"] = known[_identity(clean)]  # the highlight's own label, never the caller's
        if not isinstance(clean["label"], str) or not LABEL.fullmatch(clean["label"]):
            raise ValueError(f"clip {clean['id']}: label must be plain text")
        if not clean["from_tick"] <= clean["tick"] <= clean["to_tick"]:
            raise ValueError(f"clip {clean['id']}: its window must hold its tick")
        out.append(clean)
    if len({c["id"] for c in out}) != len(out):
        raise ValueError("two clips share an id")
    return out


def running_spans(samples, from_tick, to_tick):
    """Wall-clock spans [(t0, t1)] in which the game ran ticks inside (from_tick, to_tick], from (time, tick) samples.
    Paused stretches (the tick standing still between slices) fall out, so they never freeze a clip."""
    spans = []
    for (t0, k0), (t1, k1) in zip(samples, samples[1:]):
        if k1 > k0 and k0 >= from_tick and k1 <= to_tick:
            if spans and abs(spans[-1][1] - t0) < 1e-9:
                spans[-1] = (spans[-1][0], t1)
            else:
                spans.append((t0, t1))
    return spans


def select_filter(spans, origin, grab_fps, slow=1.0):
    """ffmpeg filter keeping the frames inside spans (wall clock; origin = the recording's first frame), re-timed back to
    back and slowed by `slow`."""
    keep = "+".join(f"between(t,{a - origin:.3f},{b - origin:.3f})" for a, b in spans)
    return f"select='{keep}',setpts=N*{slow:.4f}/{grab_fps}/TB"


# ---- film (game host)

def game_pid(container):
    """Host pid of the game in a container: the largest Stronghold Crusader.exe (the others are Wine launcher stubs)."""
    out = subprocess.run(["docker", "top", container, "-eo", "pid,rss,args"], check=True, capture_output=True, text=True).stdout
    rows = [line.split(None, 2) for line in out.splitlines()[1:]]
    rows = [r for r in rows if len(r) == 3 and "Stronghold Crusader.exe" in r[2]]
    if not rows:
        raise RuntimeError(f"no game process in {container}")
    return max(rows, key=lambda r: int(r[1]))[0]


class _Grid:
    """Receives view.Camera.from_game's screen grid without its first look(), which refuses an off-map centre."""

    def __init__(self, cell, at, center):
        self.cells = cell


class Camera:
    """Centres a tile by writing the game's view position, as the game's own focusOnTile does: view = ((col - half
    cols) * 32, (row - half rows) * 8) for the tile's screen-grid cell. A paused match shows the move once ticks run."""

    def __init__(self, pid, center):
        from types import SimpleNamespace
        from bridge import memory, view
        self.pid, self.memory = pid, memory
        self.cells = view.Camera.from_game.__func__(_Grid, SimpleNamespace(pid=pid), center).cells  # (x, y) -> (row, col)

    def aim(self, x, y):
        # ponytail: ground-grid centring ignores height, so a lord on a keep top on high ground sits in the upper third
        # (Wolf's Height); add the tile's height layer once its screen-pixel scale is calibrated.
        if (x, y) not in self.cells:  # a centroid off the drawn map: its nearest drawn tile
            x, y = min(self.cells, key=lambda p: (p[0] - x) ** 2 + (p[1] - y) ** 2)
        r, c = self.cells[(x, y)]
        i32, write = self.memory.i32, self.memory.write_i32
        view = ((c - i32(self.pid, VRS + 0xAC)) * 32, (r - i32(self.pid, VRS + 0xB0)) * 8)
        write(self.pid, VRS + 0x78, view[0])
        write(self.pid, VRS + 0x7C, view[1])
        return view


class Recorder:
    """Host ffmpeg grabbing the container's display losslessly, with wall-clock frame times kept (-copyts), plus a
    (time, tick) clock read from the game, so clips can be cut by game tick afterwards."""

    def __init__(self, pid, path, fps, offset=0, region=REGION):
        from bridge import memory
        self.pid, self.path, self.memory, self.samples, self.stop = pid, path, memory, [], threading.Event()
        self.offset = offset  # game tick at match tick 0
        size, at = region.split("+")
        self.proc = subprocess.Popen(
            ["nsenter", "-t", str(pid), "-n", "-i", "ffmpeg", "-loglevel", "error", "-n", "-f", "x11grab",
             "-framerate", str(fps), "-video_size", size, "-i", ":99+" + at, "-copyts", "-c:v", "libx264", "-preset",
             "ultrafast", "-qp", "0", "-pix_fmt", "yuv444p", str(path)], stdin=subprocess.PIPE)
        self.thread = threading.Thread(target=self._clock, daemon=True)
        self.thread.start()

    def _clock(self):
        while not self.stop.is_set():
            self.samples.append((time.time(), self.memory.i32(self.pid, self.memory.TICK) - self.offset))
            time.sleep(0.01)

    def close(self):
        self.stop.set()
        self.thread.join()
        self.proc.communicate(b"q", timeout=60)
        if self.proc.returncode:
            raise RuntimeError(f"ffmpeg exited {self.proc.returncode}")


def probe(path):
    """{width, height, duration, codec, start} of a media file's first video stream."""
    out = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries",
                          "stream=width,height,codec_name:format=duration,start_time", "-of", "json", str(path)],
                         check=True, capture_output=True, text=True).stdout
    data = json.loads(out)
    stream, fmt = data["streams"][0], data["format"]
    return {"width": stream["width"], "height": stream["height"], "codec": stream["codec_name"],
            "duration": round(float(fmt.get("duration") or 0), 2), "start": float(fmt.get("start_time") or 0)}


def grabbed(raw, spans):
    """Frames of a recording inside spans: a steady grab has about played seconds x grab fps."""
    origin = probe(raw)["start"]
    out = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries", "packet=pts_time", "-of", "csv=p=0",
                          str(raw)], check=True, capture_output=True, text=True).stdout.split()
    times = [float(t.strip(",")) for t in out if t.strip(",")]
    times = [t if t > 1e6 else t + origin for t in times]  # wall clock under -copyts, else relative to the first frame
    return sum(any(a <= t <= b for a, b in spans) for t in times)


def peak(raw, timeline):
    """Output time of the largest scene change on a clip's timeline: a gate or wall falling in a mostly still shot."""
    out = subprocess.run(["ffmpeg", "-loglevel", "error", "-i", str(raw), "-vf",
                          f"{timeline},scale=256:-2,select=gte(scene\\,0),metadata=print:file=-", "-f", "null", "-"],
                         check=True, capture_output=True, text=True).stdout
    scores = [(float(s), float(t)) for t, s in re.findall(r"pts_time:([0-9.]+)\s+lavfi\.scene_score=([0-9.]+)", out)]
    return max(scores)[1] if scores else None


def cut(total, seconds, at=None):
    """[start, end] of a `seconds` cut of a `total`-second timeline: ending at its end, or with `at` 40% of the way in."""
    end = total if at is None else at + 0.6 * seconds
    end = min(total, max(end, seconds))
    return max(0.0, end - seconds), end


def encode(raw, spans, files, poster, *, ticks, tps, grab_fps, fps, width, crf, webp_quality, seconds, anchor="end"):
    """Cut the raw recording to the clip's running spans, slow it to `tps` game ticks per second, keep `seconds` of it
    (the end, or around the largest scene change for anchor "peak"), scale, and write each {format: path} at `fps` plus
    a PNG poster (the cut's last frame). Returns the cut."""
    origin = probe(raw)["start"]  # wall clock of the first frame, kept by -copyts
    if not spans or not spans[0][0] - 30 < origin < spans[-1][1]:
        raise RuntimeError(f"recording start {origin} does not line up with the game clock (spans {spans[:1]})")
    look = f"scale={width}:-2:flags=lanczos"
    played = sum(b - a for a, b in spans)
    slow = max(1.0, ticks / played / tps)
    timeline = f"{select_filter(spans, origin, grab_fps, slow)},fps={fps}"
    start, end = cut(played * slow, seconds, peak(raw, timeline) if anchor == "peak" else None)
    vf = f"{timeline},trim={start:.3f}:{end:.3f},setpts=PTS-STARTPTS,{look}"
    run = lambda *args: subprocess.run(["ffmpeg", "-loglevel", "error", "-n", *args], check=True)  # noqa: E731  -n: fresh scratch names only
    codecs = {"mp4": ["-c:v", "libx264", "-preset", "slow", "-crf", str(crf), "-pix_fmt", "yuv420p", "-movflags", "+faststart",
                      "-r", str(fps)],
              "webm": ["-c:v", "libvpx-vp9", "-crf", str(crf + 6), "-b:v", "0", "-r", str(fps)],
              "webp": ["-c:v", "libwebp_anim", "-quality", str(webp_quality), "-compression_level", "6", "-loop", "0"]}
    for fmt, path in files.items():
        run("-i", str(raw), "-vf", vf, "-an", *codecs[fmt], str(path))
    # 256 colours: the game's 16-bit art keeps its look at a third of the size
    run("-i", str(raw), "-frames:v", "1", "-vf", f"{timeline},trim=start={max(start, end - 2.0 / fps):.3f},{look},"
        "split[a][b];[a]palettegen=max_colors=256:stats_mode=single[p];[b][p]paletteuse=dither=sierra2_4a", "-f", "image2",
        str(poster))
    return [round(start, 2), round(end, 2)]


def output_dir(path):
    """The private destination: an absolute path with no symlink in it, never inside a git checkout (any revision of
    this repository, or any other) or a tree holding this module (clips are game footage)."""
    out = Path(path).expanduser().absolute()
    for folder in (out, *out.parents):
        if folder.is_symlink():
            raise ValueError(f"output directory {out} must not be or pass through a symlink ({folder})")
        if (folder / ".git").exists() or (folder / "eval" / "clips.py").is_file() or folder == Path(__file__).resolve().parents[1]:
            raise ValueError(f"output directory {out} is inside a checkout of this repository; film outside it")
    return out


def publish(scratch, out_dir, name):
    """Move a finished file from the private scratch directory into OUT_DIR by rename: an entry already at the name,
    even a symlink, is replaced, never written through."""
    if (out_dir / name).is_symlink():
        raise ValueError(f"{out_dir / name} is a symlink; refusing to publish over it")
    os.replace(Path(scratch) / name, out_dir / name)


def film(episode, out_dir, *, match, key=None, replay=None, clips=None, image=None, tps=TPS, grab_fps=GRAB_FPS, fps=25,
         width=960, region=REGION, crf=27, seconds=SECONDS, webp_quality=50, formats=("mp4",), keep_raw=False,
         replace=False, container_factory=None, log=print):
    """Film the planned clips during one replay of the log; return the manifest (also written to OUT_DIR) once the
    filmed replay is REPLAY-SAME. Everything is checked before the container starts: the match stem, the scenario
    (one of this repository's), the seed, every clip and the output directory. Raises ValueError("REPLAY-DIFF...")
    when the replay differs. OUT_DIR must not already hold this match's published files (any <stem>-*.clip.* or
    <stem>.clips.json) unless REPLACE: a report must never sit beside footage it does not describe. With REPLACE the
    old manifest is removed before any media is published and the new one is published last. Destination checks
    assume no other writer renames the destination during a run."""
    from env.container import BridgeContainer
    match = public_stem(match)
    out_dir = output_dir(out_dir)
    entries, start, slices, marks = paired(episode, key=key, replay=replay)
    scenario, seed = start.get("scenario_name"), start.get("seed")
    if scenario not in _SCENARIOS:
        raise ValueError(f"scenario {scenario!r} is not one of this repository's")
    if type(seed) is not int:
        raise ValueError(f"seed {seed!r} is not an integer")
    if any(f not in MEDIA for f in formats) or not formats:
        raise ValueError(f"formats must be some of {', '.join(MEDIA)}")
    for name, value in (("tps", tps), ("seconds", seconds)):
        if type(value) not in (int, float) or not 0 < value <= 1000:
            raise ValueError(f"{name} must be a positive number, got {value!r}")
    for name, value in (("grab_fps", grab_fps), ("fps", fps), ("width", width), ("crf", crf), ("webp_quality", webp_quality)):
        if type(value) is not int or not 0 < value <= 4096:
            raise ValueError(f"{name} must be a positive integer, got {value!r}")
    if not isinstance(region, str) or not REGION_SHAPE.fullmatch(region):
        raise ValueError(f"region must look like {REGION}, got {region!r}")
    if clips is None:
        clips = plan(marks, end_tick=slices[-1]["tick"], match=match)
    clips = check_clips(clips, match, slices, marks)
    if not clips:
        raise ValueError("no highlight to film")
    names = [f"{match}.clips.json"] + [clip_file(match, c["kind"], c["slice"], ext) for c in clips for ext in (*formats, "png", "mkv")]
    if any((out_dir / n).is_symlink() for n in names):
        raise ValueError(f"an output name in {out_dir} is a symlink; refusing to write through it")
    kinds = "|".join(k.replace("_", "-") for k in KINDS)
    ours = re.compile(rf"{re.escape(match)}(\.clips\.json|-({kinds})-s[0-9]+\.clip\.[a-z0-9]+)")
    old = sorted(n for n in (os.listdir(out_dir) if out_dir.is_dir() else ()) if ours.fullmatch(n))
    if old and not replace:
        raise ValueError(f"{out_dir} already holds {match}'s published files ({', '.join(old)}); pass --replace to film over them")
    out_dir.mkdir(parents=True, exist_ok=True)
    output_dir(out_dir)  # still no symlink after creating it
    slice_ticks = _slice_ticks(start)
    factory = container_factory or BridgeContainer
    kwargs = {"vnc": True, "speed": SPEED, **protocol(start)}  # vnc also draws every frame (BENCH_DRAW_EVERY=1)
    if image:
        kwargs["image"] = image
    todo, raws = list(clips), {}
    state = {"camera": None, "recorder": None, "clip": None}
    with TemporaryDirectory(dir=out_dir, prefix=".clips-tmp-") as scratch, factory(scenario, seed, **kwargs) as container:
        pid = game_pid(container.name)
        from bridge import memory
        offset = memory.i32(pid, memory.TICK) - start.get("tick", 0)  # paused at the match's first tick

        def at(tick):  # the game is paused at `tick`; the next slice runs about slice_ticks more
            rec = state["recorder"]
            if rec is not None and tick >= state["clip"]["to_tick"]:
                rec.close()
                raws[state["clip"]["id"]] = rec
                state["recorder"] = state["clip"] = None
            if state["recorder"] is None and todo and tick + slice_ticks > todo[0]["from_tick"]:
                clip = state["clip"] = todo.pop(0)
                if state["camera"] is None:
                    state["camera"] = Camera(pid, (clip["x"], clip["y"]))
                view = state["camera"].aim(clip["x"], clip["y"])
                log(f"clip {clip['id']}: tile ({clip['x']},{clip['y']}) view {view}, ticks {clip['from_tick']}-{clip['to_tick']}")
                raw = Path(scratch) / clip_file(match, clip["kind"], clip["slice"], "mkv")
                state["recorder"] = Recorder(pid, raw, grab_fps, offset, region)

        try:
            at(start.get("tick", 0))
            _play_slices(entries, start, slices, container, lambda entry, states: at(entry["tick"]))
        finally:
            if state["recorder"] is not None:
                state["recorder"].close()
                raws[state["clip"]["id"]] = state["recorder"]
        with TemporaryDirectory() as logs:
            container.logs(logs)
            paths = list(Path(logs).rglob("episode-*.jsonl"))
            if len(paths) != 1:
                raise ValueError("REPLAY-DIFF: expected exactly one canonical log")
            verdict = compare(entries, read_log(paths[0]), key, container.log_key)
        if verdict not in VERDICTS:
            raise ValueError(f"REPLAY-DIFF: unexpected verdict {verdict!r}")
        log(f"film replay: {verdict} ({len(slices)} slices)")
        made = []
        for clip in clips:
            rec = raws.get(clip["id"])
            if rec is None:
                raise RuntimeError(f"clip {clip['id']} was never recorded")
            spans = running_spans(rec.samples, clip["from_tick"], clip["to_tick"])
            played, ticks = sum(b - a for a, b in spans), clip["to_tick"] - clip["from_tick"]
            log(f"clip {clip['id']}: {ticks} ticks in {played:.2f} s of play ({ticks / max(played, 1e-9):.0f} ticks/s), "
                f"{grabbed(rec.path, spans)} frames grabbed of {played * grab_fps:.0f} at {grab_fps} fps")
            files = {fmt: Path(scratch) / clip_file(match, clip["kind"], clip["slice"], fmt) for fmt in formats}
            poster = Path(scratch) / clip_file(match, clip["kind"], clip["slice"], "png")
            span = encode(rec.path, spans, files, poster, ticks=ticks, tps=tps, grab_fps=grab_fps, fps=fps, width=width,
                          crf=crf, seconds=seconds, anchor="peak" if clip["kind"] in PEAK else "end", webp_quality=webp_quality)
            made.append(manifest_clip(match, clip, span, {fmt: (path, probe(path)) for fmt, path in files.items()}, poster))
            log(f"clip {clip['id']}: " + ", ".join(f"{m['src']} {m['bytes']} B {m['width']}x{m['height']} {m['duration']} s {m['codec']}"
                                                  for m in made[-1]["media"].values()))
        manifest = {"format": FORMAT, "match": match,
                    "replay": {"verdict": verdict, "authenticated": VERDICTS[verdict], "keyed": key is not None,
                               "slices": len(slices), "scenario": scenario, "seed": seed},
                    "clips": made}
        fd = os.open(Path(scratch) / names[0], os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o644)
        with os.fdopen(fd, "w") as f:
            f.write(json.dumps(manifest, indent=1) + "\n")
        (out_dir / names[0]).unlink(missing_ok=True)  # an old report goes before the media it describes changes
        for clip in clips:  # media and posters first, the manifest last
            for ext in (*formats, "png", *(("mkv",) if keep_raw else ())):
                publish(scratch, out_dir, clip_file(match, clip["kind"], clip["slice"], ext))
        publish(scratch, out_dir, names[0])
    return manifest


def manifest_clip(match, clip, span, media, poster):
    """One public manifest entry, built field by field from checked values: file names are derived, never copied."""
    out = {k: clip[k] for k in ("id", "kind", "label", "slice", "tick", "x", "y", "players", "from_tick", "to_tick")}
    out["cut"] = [float(span[0]), float(span[1])]
    out["media"] = {}
    for fmt, (path, info) in media.items():
        if not CODEC.fullmatch(str(info["codec"])):
            raise ValueError(f"unexpected codec {info['codec']!r}")
        out["media"][fmt] = {"src": clip_file(match, clip["kind"], clip["slice"], fmt), "bytes": _count(path.stat().st_size, "bytes"),
                             "width": _count(info["width"], "width"), "height": _count(info["height"], "height"),
                             "codec": info["codec"], "duration": float(info["duration"])}
    out["poster"] = clip_file(match, clip["kind"], clip["slice"], "png") if Path(poster).is_file() else None
    return out


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="action", required=True)
    for name in ("plan", "film"):
        p = sub.add_parser(name, allow_abbrev=False)  # no --key prefix of --key-file: a key never goes in argv
        p.add_argument("episode", help="signed episode log (*.jsonl)")
        p.add_argument("--match", required=True, help="public name of the match: the replay page's file stem")
        p.add_argument("--replay", help="replay rows (*.replay.jsonl) to take highlights from; must be this episode's")
        p.add_argument("--key-file", help="the episode log's HMAC key: a private file (mode 0600) or /dev/fd/N. "
                       "Without one the original log is compared on its records only")
        p.add_argument("--top", type=int, default=3)
        p.add_argument("--kinds", default=",".join(KINDS), help="highlight kinds, best first")
        p.add_argument("--lead", type=int, default=LEAD)
        p.add_argument("--tail", type=int, default=TAIL)
        p.add_argument("--only", help="film only the clip with this id or kind")
        if name == "film":
            p.add_argument("--out", required=True, help="private directory for clips, posters and the manifest (outside the repo)")
            p.add_argument("--image", help="bridge image (default: $BENCH_IMAGE)")
            p.add_argument("--tps", type=float, default=TPS, help="clip playback in game ticks per second")
            p.add_argument("--seconds", type=float, default=SECONDS, help="clip length")
            p.add_argument("--grab-fps", type=int, default=GRAB_FPS)
            p.add_argument("--fps", type=int, default=25)
            p.add_argument("--width", type=int, default=960, help="clip width; height keeps 16:9 (540 at 960)")
            p.add_argument("--region", default=REGION, help="screen region to grab, WxH+X,Y")
            p.add_argument("--crf", type=int, default=27)
            p.add_argument("--webp-quality", type=int, default=50)
            p.add_argument("--formats", default="mp4", help="some of mp4, webm, webp")
            p.add_argument("--keep-raw", action="store_true", help="keep the lossless recordings beside the clips")
            p.add_argument("--replace", action="store_true", help="film over this match's published files in --out "
                           "(the old manifest is removed first, the new one published last)")
    a = parser.parse_args(argv)
    key = read_key(a.key_file) if a.key_file else None
    kinds = tuple(a.kinds.split(","))
    if any(k not in KINDS for k in kinds):
        parser.error(f"--kinds must be some of {', '.join(KINDS)}")
    if a.action == "film":
        output_dir(a.out)  # refuse an in-repo destination before any planning or capture
    clips = plan_episode(a.episode, match=a.match, key=key, replay=a.replay, kinds=kinds, top=a.top, lead=a.lead, tail=a.tail)
    if a.only:
        clips = [c for c in clips if a.only in (c["id"], c["kind"])]
    if a.action == "plan":
        print(json.dumps(clips, indent=1))
        return 0
    try:
        film(a.episode, a.out, match=a.match, key=key, replay=a.replay, clips=clips, image=a.image, tps=a.tps, seconds=a.seconds,
             grab_fps=a.grab_fps, fps=a.fps, width=a.width, region=a.region, crf=a.crf, webp_quality=a.webp_quality,
             formats=tuple(a.formats.split(",")), keep_raw=a.keep_raw, replace=a.replace)
    except ValueError as exc:
        if "REPLAY-DIFF" in str(exc):
            print(exc, file=sys.stderr)
            return 1
        raise
    return 0


if __name__ == "__main__":
    sys.exit(main())
