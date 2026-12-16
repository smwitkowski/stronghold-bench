"""Spectator replays: convert logs to *.replay.jsonl, find highlights, render self-contained pages.

  python -m eval.replay_viewer build SRC_DIR [SRC_DIR ...] -o OUT_DIR [--p1 bot:siege] [--include-transcripts] [--home HREF]
      episodes (+ a live <match>.replay.jsonl capture, or sh-q17 telemetry) -> replays, pages, index. Model transcripts (<log>.p1/.p2.messages.jsonl) are
      private: their reasoning goes into a page only with --include-transcripts; without it pages carry signed-log orders.
  python -m eval.replay_viewer convert EPISODE -o X.replay.jsonl [--telemetry T]
  python -m eval.replay_viewer render X.replay.jsonl -o X.html          any replay file, validated first
  python -m eval.replay_viewer index DIR [--home HREF]                   a page per replay in DIR + DIR/index.html, validated
  python -m eval.replay_viewer capture EPISODE -o X.replay.jsonl         re-simulate in Docker for world snapshots

A replay (format 1) is a header row {kind: header, format, match, scenario, map, seed, seats, outcome, static, types,
building_sides, sources, gaps}, then one row per slice {kind: frame, slice, tick, players: {"1": {gold, population,
popularity, army, lord_hp, ...}}, units: [[id, owner, type, x, y, hp]] or null, buildings: [[id, owner, type, x, y, hp, max_hp]],
walls: {owner: [[x, y]]} (only when changed), crew: {id: [crew, max_crew]}, commands: [[player, cmd, args, ok, error]], events,
match_over}. static is {terrain: 400 row strings, elevation: 400 hex-digit rows} or nulls. A live capture
(bridge/replay_capture.py) writes the same rows without commands or events, plus each frame's signed slice fingerprint
and {kind: dropped|capture_end} markers. A replay file is unsigned: render and index rebuild every row from typed,
allow-listed slots (_public_replay) before it reaches a page.
"""
import argparse
import html
import json
import os
import re
import sys
from pathlib import Path
from urllib.parse import quote, unquote, urlsplit

from bridge.commands import SPECS
from bridge.memory import (BT_NAMES, BUILDINGS, ENGINE_NAMES, G2_BT, G4_BT, G5_BT, GOODS, MOUNTED_ENGINES, RANGED,
                           RATION_NAMES, UNIT_NAMES)
from bridge.replay_capture import PLAYER_FIELDS, _number, frame_from_states, public_outcome, void_border  # shared with live capture
from env.opponents import POLICIES
from .replay import _READ_ONLY_CMDS, _episode, _play_slices, protocol
from .verify import read_log, verify

FORMAT = 1
MAP_SIZE = 400

# Highlight thresholds (one rationale each).
CASUALTY_SPIKE = 6        # six soldier deaths in one 200-tick slice is a real fight, not attrition from one archer
COOLDOWN_SLICES = 3       # a fight spans several slices; one bookmark per three keeps the reel from stuttering
BREACH_TILES = 1          # any lost wall tile opens a path; walls are never thin by accident
LORD_DAMAGE_FRAC = 0.02   # 2% of a 150000-HP lord is a real hit; stray arrows (<1%) are noise
ARMY_SPIKE = 10           # ten new soldiers in a few slices is a recruitment wave
ARMY_SPIKE_FRAC = 0.25    # ...and must also be a quarter of the army, so big armies need a big wave
ARMY_WINDOW = 3           # slices to look back for an army spike: recruits arrive over 2-3 slices
GOLD_SWING = 500          # 500 gold buys an engine or a wave; smaller moves are routine trade and tax
KIND_ORDER = ("first_blood", "casualties", "siege", "breach", "lord_damage", "lord_kill", "army_spike", "economy", "match_end")

REASONING_CHARS = 700     # per model round: the gist of a turn; whole chains of thought stay in the private transcript
GATES = {"gatehouse", "large_gatehouse"}
# Public projections: replays and pages carry only these fields. Signed inputs are logged before validation and referee
# errors carry raw exception text (paths, hosts), so nothing from a log is copied whole.
EVENT_TYPES = {"month_end", "match_alert", "order_stalled", "build_refused", "demolish_refused", "trade_refused", "lord_died",
               "enemy_lord_died", "siege_arrived", "siege_defeated", "game_over", "granary_empty"}
EVENT_NUMBERS = {"player", "tick", "month", "gold", "population", "popularity", "food_stock", "army", "enemy_army", "tax",
                 "x", "y", "tiles", "built", "qty", "completed", "lots", "target_id", "building_id", "attackers"}
BUILDING_TYPES = frozenset(BUILDINGS) | frozenset(n for t in (BT_NAMES, G2_BT, G4_BT, G5_BT) for n in t.values()) | {"keep"}
# Coded event fields and every value the bridge can emit for them (bridge/game.py); prose reasons are never copied.
EVENT_CODES = {"reason": frozenset({"unreachable_target"}), "building": BUILDING_TYPES, "good": frozenset(GOODS),
               "rations": frozenset(RATION_NAMES)}
# The unit token is what bridge/referee.py writes: a UNIT_NAMES name, or the raw type number when it has none.
ALERT = re.compile(r"(Enemy soldier entered territory|Own soldier damaged): id \d+ type (\d+|"
                   + "|".join(sorted(map(re.escape, UNIT_NAMES.values()), key=len, reverse=True)) + r")|Own lord damaged|"
                   r"Own building destroyed|Own building damaged|Granary empty|Siege engine appeared")
# Refused orders show one of these fixed categories, never the referee's error text (it can echo argument names).
REFUSALS = (("crew", "no crew or ammunition"), ("ammunition", "no crew or ammunition"), ("needs", "cannot afford"),
            ("not yet spent", "cannot afford"),  # "<n> wood cost <g> gold (...); you have <b> not yet spent"
            ("afford", "cannot afford"), ("not free", "site blocked"), ("cannot place", "site blocked"),
            ("unreachable", "unreachable"), ("market", "needs a market"), ("argument", "invalid arguments"))
STAGE_REFUSAL = {"parse": "invalid order", "submit": "refused", "exec": "failed in game"}
_SIDES = {name: side for name, (_, side) in BUILDINGS.items()}


def _type_name(t):
    return UNIT_NAMES.get(t) or ENGINE_NAMES.get(t) or f"unit_{t}"


def unit_class(name):
    if name == "lord":
        return "lord"
    if name in ENGINE_NAMES.values() or name in ("laddermen", "tunneler"):
        return "siege"
    if name in {UNIT_NAMES[t] for t in RANGED if t in UNIT_NAMES}:
        return "ranged"
    if name in ("assassin", "engineer"):
        return name
    return "melee" if name in UNIT_NAMES.values() else "worker"


def _seat_defaults(start, path, fallback=None):
    """Seat labels: a league results.jsonl beside the log, a league match id, cpu:<lord> for the AI seat, then fallback."""
    scenario = start.get("scenario") or {}
    name = start.get("scenario_name") or ""
    ai = scenario.get("mvm", scenario).get("ai_seat")
    seats = {"1": "seat 1", "2": "seat 2", **(fallback or {})}
    # league ids: quote(a)-vs-quote(b)-s<seed>-<seat>, where seat 2 swaps a and b
    if (m := re.fullmatch(r"(.+?)-vs-(.+?)-s\d+(?:-([12]))?", Path(path).name.removesuffix(".jsonl").removesuffix(".episode"))):
        a, b = unquote(m.group(1)), unquote(m.group(2))
        seats = {"1": b, "2": a} if m.group(3) == "2" else {"1": a, "2": b}
    if ai in (1, 2):
        seats[str(ai)] = "cpu:" + name.split("-")[1] if name.startswith("cpu-") else "cpu"
    results = Path(path).with_name("results.jsonl")
    if results.exists():
        rows = [r for r in read_log(results) if r.get("match_id") == Path(path).stem]
        if rows:
            seats.update({p: rows[-1][f"p{p}"] for p in ("1", "2") if rows[-1].get(f"p{p}")})
    return seats


def public_event(row):
    if row.get("type") not in EVENT_TYPES:
        return None
    e = {"type": row["type"]}
    e.update({k: v for k, v in row.items() if k in EVENT_NUMBERS and _number(v)})
    e.update({k: v for k, v in row.items() if k in EVENT_CODES and isinstance(v, str) and v in EVENT_CODES[k]})
    if isinstance(row.get("units"), list):
        e["units"] = len(row["units"])
    if row["type"] == "match_alert" and isinstance(row.get("text"), str) and ALERT.fullmatch(row["text"]):
        e["text"] = row["text"]
    return e


def public_args(cmd, args):
    """Only fields the command's schema declares, typed: numbers, enum strings, and id lists as counts."""
    props = SPECS.get(cmd, {}).get("properties", {})
    out = {}
    for k, v in (args if isinstance(args, dict) else {}).items():
        spec = props.get(k)
        if spec is None:
            continue
        types = spec.get("type") if isinstance(spec.get("type"), list) else [spec.get("type")]
        if type(v) is int and "integer" in types or _number(v) and "number" in types:
            out[k] = v
        elif "array" in types and isinstance(v, list) and all(type(i) is int for i in v):
            out[k] = len(v)
        elif isinstance(v, str) and v in (spec.get("enum") or ()):
            out[k] = v
    return out


def refusal(row):
    error = str(row.get("error") or "").lower()
    return next((label for pattern, label in REFUSALS if pattern in error), STAGE_REFUSAL.get(row.get("stage"), "refused"))


def legacy_input_seq(row, previous):
    """The input a pre-input_seq submission answers: the record just before it, if that is the same seat's same command
    (the bench-v2 referee wrote each submission right after its input, under the lock). Exec rows are never linked."""
    if (row.get("kind") == "submission" and isinstance(previous, dict) and previous.get("kind") == "input"
            and previous.get("player") == row.get("player") and previous.get("cmd") == row.get("cmd")
            and type(previous.get("seq")) is int and row.get("seq") == previous["seq"] + 1):
        return previous["seq"]
    return None


def from_episode(path, *, key=None, seats=None, rows=None):
    """Replay rows from a signed episode log alone: orders, events, monthly economy and the outcome; no world snapshots.
    rows: the log's rows already read (path still names the match)."""
    rows = read_log(path) if rows is None else rows
    if key is not None and not (audit := verify(rows, key))["valid"]:
        raise ValueError("invalid episode log: " + "; ".join(audit["errors"]))
    if not rows or rows[0].get("kind") != "start":
        raise ValueError("expected an episode log starting with a start record")
    start = rows[0]
    scenario = start.get("scenario") or {}
    frames, events, by_seq, outcome = [], [], {}, None
    commands = {}
    previous = None
    for row in rows:
        kind = row.get("kind")
        if kind == "input" and row.get("cmd") not in _READ_ONLY_CMDS and row.get("cmd") != "end_turn" and row.get("player") in (1, 2):
            cmd = row.get("cmd") if row.get("cmd") in SPECS else "unknown"
            by_seq[row.get("seq")] = command = [row["player"], cmd, public_args(cmd, row.get("args")), True, None]
            commands.setdefault(row.get("slice"), []).append(command)
        elif kind in ("submission", "command") and row.get("ok") is False:
            # Logs before input_seq (bench-v2) wrote each submission right after its input; exec rows stay unlinked.
            seq = row["input_seq"] if "input_seq" in row else legacy_input_seq(row, previous)
            if seq in by_seq:
                by_seq[seq][3:] = [False, refusal(row)]
        elif kind == "event" and (event := public_event(row)) is not None:
            events.append(event)
        elif kind == "slice":
            number = row.get("slice", len(frames))
            players = {}
            for e in events:
                if e.get("type") == "month_end" and e.get("player") in (1, 2):
                    seat = players.setdefault(str(e["player"]), {})
                    seat.update({k: e[k] for k in ("gold", "population", "popularity") if k in e})
                    if "army" in e:
                        seat["army"] = e["army"]
                        players.setdefault(str(3 - e["player"]), {}).setdefault("army", e.get("enemy_army"))
            frames.append({"kind": "frame", "slice": number, "tick": row.get("tick"), "players": players,
                           "units": None, "buildings": None, "commands": commands.pop(number, []),
                           "events": events, "match_over": public_outcome(row.get("match_over"))})
            events = []
        elif kind == "match_end":
            outcome = public_outcome(row.get("outcome"))
        previous = row
    if frames and events:
        frames[-1]["events"] += events
    header = {"kind": "header", "format": FORMAT, "match": Path(path).name.removesuffix(".jsonl").removesuffix(".episode"),
              "scenario": start.get("scenario_name"), "map": scenario.get("save"), "seed": start.get("seed"),
              "seats": _seat_defaults(start, path, seats), "outcome": outcome,
              "slice_ticks": scenario.get("slice_ticks"), "tick_budget": start.get("tick_budget"), "map_size": MAP_SIZE,
              "view": "god", "visibility": None, "static": {"terrain": None}, "types": {}, "building_sides": _SIDES,
              "sources": [{"kind": "episode", "file": Path(path).name, "verified": key is not None}],
              "gaps": ["no unit, building or wall snapshots (episode log only)", "economy is monthly",
                       "no terrain layer", "P1/P2 is an owner filter, not the seat's camera"]}
    return _finish([header, *frames])


def from_telemetry(telemetry_path, episode_path, *, key=None, seats=None, rows=None, telemetry=None):
    """Episode replay plus sh-q17 per-slice ground truth: units of both seats, seat-2 buildings and walls. rows,
    telemetry: the two files' rows already read."""
    rows = from_episode(episode_path, key=key, seats=seats, rows=rows)
    header, frames = rows[0], {f["slice"]: f for f in rows[1:]}
    last_walls = None
    for row in read_log(telemetry_path) if telemetry is None else telemetry:
        frame = frames.get(row.get("slice"))
        if frame is None:
            continue
        frame["units"] = [[u[0], u[2], _type_name(u[1]), u[3], u[4], u[5]] for u in row.get("units", [])]
        frame["buildings"] = [[b[0], 2, b[1], b[2], b[3], b[4], b[5]] for b in row.get("b2", [])]
        walls = sorted(map(list, row.get("walls2", [])))
        if walls != last_walls:
            frame["walls"] = {"2": walls}
            last_walls = walls
        gold = (row.get("bot") or {}).get("gold_idle", [None])[0]
        previous = frames.get(row["slice"] - 1)
        if gold is not None and previous is not None:  # read before this slice's orders: the previous slice's end
            previous["players"].setdefault("1", {})["gold"] = gold
    header["sources"].append({"kind": "telemetry", "file": Path(telemetry_path).name})
    header["gaps"] = ["no terrain layer", "no seat-1 buildings or walls", "civilian unit types unnamed (unit_<n>)",
                      "economy is monthly except seat-1 gold", "P1/P2 is an owner filter, not the seat's camera"]
    return _finish([header, *frames.values()])


GROUND, HEIGHTS = re.compile(r"[~fT^,. ]*"), re.compile(r"[0-9a-f ]*")  # bridge.replay_capture.static_layer's alphabet
FINGERPRINT = re.compile(r"[0-9a-f]{64}")
UNIT_TYPES = frozenset(UNIT_NAMES.values()) | frozenset(ENGINE_NAMES.values()) | frozenset(MOUNTED_ENGINES.values())
CIVILIAN = re.compile(r"unit_\d{1,4}")  # telemetry's unnamed civilian types (_type_name)
OWNER_GAP = "P1/P2 is an owner filter, not the seat's camera"
CAPTURE_GAP = "some slices have no capture (dropped, unmatched or past the size bound)"
RAW_GAP = "no orders or events: build merges them from the signed episode"
# Every gap label this module writes; a replay file keeps only these.
KNOWN_GAPS = frozenset({OWNER_GAP, CAPTURE_GAP, RAW_GAP, "no terrain layer", "economy is monthly",
                        "no unit, building or wall snapshots (episode log only)", "no seat-1 buildings or walls",
                        "civilian unit types unnamed (unit_<n>)", "economy is monthly except seat-1 gold"})
# Public names for a replay file come from this repository's scenarios, never from the file.
_SCENARIOS = {p.stem: json.loads(p.read_text(encoding="utf-8")).get("save")
              for p in (Path(__file__).resolve().parent.parent / "bridge" / "scenarios").glob("*.json")}
# Seat labels a file may keep: this repository's bot policies and CPU lords; model names and free text become "seat N".
SEAT_LABELS = frozenset({"seat 1", "seat 2", "cpu", *POLICIES} | {"cpu:" + n.split("-")[1] for n in _SCENARIOS if n.startswith("cpu-")})
REFUSAL_LABELS = frozenset({label for _, label in REFUSALS} | set(STAGE_REFUSAL.values()) | {"refused"})


def _int(v):
    return type(v) is int


def _hp(v):
    return v is None or _number(v)


def _player_value(k, v):
    return v is None or ((v in RATION_NAMES or _int(v)) if k == "rations" else _number(v))


MAX_IDS = 1000  # an id list is published as its length


def id_count_ok(spec, v):
    """An id-list length as public_args writes it: only arrays of integer ids are published (coordinate lists never
    are), as a count within the schema's minItems..maxItems (capped at MAX_IDS)."""
    return ((spec.get("items") or {}).get("type") == "integer" and type(v) is int
            and spec.get("minItems", 0) <= v <= min(spec.get("maxItems", MAX_IDS), MAX_IDS))


def _args_ok(cmd, args):
    """args as public_args leaves them: declared fields only, numbers, id-list counts and enum strings."""
    props = SPECS.get(cmd, {}).get("properties", {})
    if not isinstance(args, dict):
        return False
    for k, v in args.items():
        spec = props.get(k)
        if spec is None:
            return False
        types = spec.get("type") if isinstance(spec.get("type"), list) else [spec.get("type")]
        if "array" in types:
            if not id_count_ok(spec, v):
                return False
        elif not (_int(v) and "integer" in types or _number(v) and "number" in types
                  or isinstance(v, str) and v in (spec.get("enum") or ())):
            return False
    return True


def _event_ok(e):
    if not isinstance(e, dict):
        return False
    public = public_event(e)
    if public is not None and _int(e.get("units")):
        public["units"] = e["units"]
    return public == e


def _public_replay(rows, name=None):
    """Any replay file (built, raw capture, or hand-made) rebuilt from typed, allow-listed slots before it renders:
    the header is generated here (names from this repository's scenarios, gap labels from KNOWN_GAPS, the match from
    the file name), and every frame field is checked. Raises ValueError on a malformed slot, so nothing unvalidated
    reaches a page."""
    def need(ok):
        if not ok:
            raise ValueError("malformed replay")
    need(rows and isinstance(rows[0], dict) and rows[0].get("kind") == "header" and rows[0].get("format") == FORMAT)
    head = rows[0]
    static = head.get("static") or {}
    need(isinstance(static, dict))
    for layer, chars in (("terrain", GROUND), ("elevation", HEIGHTS)):
        layer_rows = static.get(layer)
        need(layer_rows is None or (isinstance(layer_rows, list) and len(layer_rows) == MAP_SIZE and all(
            isinstance(r, str) and len(r) == MAP_SIZE and chars.fullmatch(r) for r in layer_rows)))
    terrain, elevation = void_border(static.get("terrain"), static.get("elevation"))  # older captures drew it as water
    static = {"terrain": terrain, "elevation": elevation}
    frames, complete, raw = {}, True, False
    for row in rows[1:]:
        need(isinstance(row, dict))
        if row.get("kind") in ("dropped", "capture_end"):
            complete = False
            continue
        need(row.get("kind") == "frame" and _int(row.get("slice")) and (row.get("tick") is None or _int(row["tick"]))
             and row["slice"] not in frames)
        units, buildings, players = row.get("units"), row.get("buildings"), row.get("players")
        need(units is None or isinstance(units, list) and all(
            isinstance(u, list) and len(u) == 6 and _int(u[0]) and _int(u[1]) and (u[2] in UNIT_TYPES or isinstance(u[2], str)
            and CIVILIAN.fullmatch(u[2])) and _int(u[3]) and _int(u[4]) and _hp(u[5]) for u in units))
        need(buildings is None or isinstance(buildings, list) and all(
            isinstance(b, list) and len(b) == 7 and _int(b[0]) and _int(b[1]) and b[2] in BUILDING_TYPES and _int(b[3])
            and _int(b[4]) and _hp(b[5]) and _hp(b[6]) for b in buildings))
        need(isinstance(players, dict) and set(players) <= {"1", "2"} and all(
            isinstance(v, dict) and set(v) <= {*PLAYER_FIELDS, "army"} and all(_player_value(k, x) for k, x in v.items())
            for v in players.values()))
        frame = {"kind": "frame", "slice": row["slice"], "tick": row.get("tick"), "players": players, "units": units,
                 "buildings": buildings, "match_over": public_outcome(row.get("match_over"))}
        if "crew" in row:
            crew = row["crew"]
            need(isinstance(crew, dict) and all(isinstance(i, str) and i.isdigit() and isinstance(c, list) and len(c) == 2
                                                and _int(c[0]) and (c[1] is None or _int(c[1])) for i, c in crew.items()))
            frame["crew"] = crew
        if "walls" in row:
            walls = row["walls"]
            need(isinstance(walls, dict) and set(walls) <= {"1", "2"} and all(
                isinstance(ts, list) and all(isinstance(t, list) and len(t) == 2 and _int(t[0]) and _int(t[1]) for t in ts)
                for ts in walls.values()))
            frame["walls"] = walls
        commands, events = row.get("commands"), row.get("events")
        raw = raw or commands is None
        commands, events = commands or [], events or []
        need(isinstance(commands, list) and all(
            isinstance(c, list) and len(c) == 5 and c[0] in (1, 2) and type(c[0]) is int and (c[1] in SPECS or c[1] == "unknown")
            and _args_ok(c[1], c[2]) and type(c[3]) is bool and (c[4] is None or c[4] in REFUSAL_LABELS) for c in commands))
        need(isinstance(events, list) and all(map(_event_ok, events)))
        frame.update(commands=commands, events=events)
        if isinstance(row.get("fingerprint"), str) and FINGERPRINT.fullmatch(row["fingerprint"]):
            frame["fingerprint"] = row["fingerprint"]
        frames[row["slice"]] = frame
    seats = head.get("seats") if isinstance(head.get("seats"), dict) else {}
    seats = {p: seats[p] if seats.get(p) in SEAT_LABELS else f"seat {p}" for p in ("1", "2")}
    if head.get("ai_seat") in (1, 2) and type(head["ai_seat"]) is int:
        seats[str(head["ai_seat"])] = "cpu"
    sources = head.get("sources") if isinstance(head.get("sources"), list) else []
    gaps = head.get("gaps") if isinstance(head.get("gaps"), list) else []
    gaps = [g for g in gaps if isinstance(g, str) and g in KNOWN_GAPS]
    for missing, label in ((raw, RAW_GAP), (not static["terrain"], "no terrain layer"), (not complete, CAPTURE_GAP)):
        if missing and label not in gaps:
            gaps.append(label)
    num = lambda v: v if _int(v) else None
    header = {"kind": "header", "format": FORMAT, "match": name,
              "scenario": head.get("scenario") if head.get("scenario") in _SCENARIOS else None,
              "map": head.get("map") if isinstance(head.get("map"), str) and head["map"] in _SCENARIOS.values() else None,
              "seed": num(head.get("seed")), "seats": seats, "outcome": public_outcome(head.get("outcome")),
              "slice_ticks": num(head.get("slice_ticks")), "tick_budget": num(head.get("tick_budget")), "map_size": MAP_SIZE,
              "view": "god", "visibility": None, "static": static, "types": {}, "building_sides": _SIDES,
              # never "verified": only a MAC checked in this run is, and a file cannot say so
              "sources": [{"kind": x["kind"]} for x in sources if isinstance(x, dict) and x.get("kind") in ("episode", "telemetry", "capture")],
              "gaps": gaps}
    return _finish([header, *(frames[k] for k in sorted(frames))])


def _capture_gaps(static, complete):
    """Gap labels are generated here, never copied from the unsigned capture."""
    return [OWNER_GAP] + ([] if static.get("terrain") else ["no terrain layer"]) + ([] if complete else [CAPTURE_GAP])


def from_capture(capture_path, episode_path, *, key=None, seats=None, rows=None, capture=None):
    """Episode replay plus its live capture (<match>.replay.jsonl from bridge.replay_capture): the signed episode keeps
    orders, events and the outcome; the validated capture adds the ground layer and each slice's units, buildings, walls,
    crew and economy. A captured frame is used only if its fingerprint and tick equal the ones signed for that slice, so a
    stale capture from another attempt never merges. Raises ValueError for a malformed capture or one that matches no slice.
    rows, capture: the two files' rows already read."""
    entries = read_log(episode_path) if rows is None else rows
    rows = from_episode(episode_path, key=key, seats=seats, rows=entries)
    header, frames = rows[0], {f["slice"]: f for f in rows[1:]}
    signed = {r.get("slice"): (r.get("tick"), r.get("fingerprint")) for r in entries if r.get("kind") == "slice"}
    capture = _public_replay(read_log(capture_path) if capture is None else capture)
    captured = {f["slice"]: f for f in capture[1:] if "fingerprint" in f and signed.get(f["slice"]) == (f["tick"], f["fingerprint"])}
    if not captured:
        raise ValueError("replay capture matches no signed slice")
    static, complete = capture[0]["static"], captured.keys() >= frames.keys()
    header["static"] = static
    for number, frame in frames.items():
        world = captured.get(number)
        if world is None:
            continue
        frame.update({k: world[k] for k in ("units", "buildings", "crew", "walls") if k in world})
        for seat, values in world["players"].items():
            frame["players"].setdefault(seat, {}).update({k: v for k, v in values.items() if k != "army"})
    header["sources"].append({"kind": "capture", "file": Path(capture_path).name})
    header["gaps"] = _capture_gaps(static, complete)
    return _finish([header, *frames.values()])


def _host_world(container):
    """(ground layer, world reader) from the replayed game's memory, read on the host as root beside a real container.
    The reader gives the paused slice's units, buildings, engine crews and walls for both seats from the same tables the
    bridge's state() reads (memory.units, memory.buildings) and the live capture's fort scan, so it needs no HTTP call: an
    older image's state() leaves a grouped lord's HP out and the match-over reply carries no state, and a call after the
    match ends would add a record after match_end to the replayed log. (None, None) when the host cannot read the game."""
    try:
        from bridge import memory
        from bridge.replay_capture import static_layer
        from .clips import game_pid
        pid = int(game_pid(container.name))
        names, units = {**BT_NAMES, **G2_BT, **G4_BT, **G5_BT}, {**UNIT_NAMES, **ENGINE_NAMES}
        terrain = memory.Terrain(pid)
        keeps = {b["owner"]: (b["x"], b["y"]) for b in memory.buildings(pid, terrain, names) if b["type"] == "keep" and b["owner"] in (1, 2)}
        static = static_layer(pid)
    except Exception as exc:  # no terrain or memory world costs the world view, never the replay
        print(f"capture: cannot read the game's memory ({type(exc).__name__}); world from state(), no terrain or walls", file=sys.stderr)
        return None, None

    def world():
        terrain = memory.Terrain(pid)
        buildings = memory.buildings(pid, terrain, names)
        forts, _ = memory.fort_snapshot(pid, terrain, buildings, keeps)
        live = [u for u in memory.units(pid) if u["type"] in units and u["hp"] > 0]
        return {"units": [[u["id"], u["owner"], units[u["type"]], u["x"], u["y"], u["hp"]] for u in live],
                "buildings": [[b["id"], b["owner"], b["type"], b["x"], b["y"], b["hp"], b["max_hp"]] for b in buildings if b["type"]],
                "crew": {str(u["id"]): [u["crew"], memory.CREW_SIZE.get(u["type"])] for u in live if "crew" in u},
                "walls": {str(p): sorted([k[1], k[2]] for k in forts[p] if k[0] == "wall") for p in (1, 2)}}
    return static, world


def capture_frames(episode_path, out_path, *, key=None, container_factory=None, image=None, check=None):
    """Re-simulate an episode in a fresh container and record each slice's world (old logs without live capture).
    check (default: on in a real container) compares the replayed canonical log with the original (eval.replay.compare;
    without a key, REPLAY-SAME (unauthenticated original)): rows are written only when it matches, every frame then
    carries its signed fingerprint, so `build` and eval.clips pair the rows with the episode, and the header keeps the
    verdict. In a real container whose game the host can read (as root), the ground layer and each slice's units,
    buildings, crews and walls come from the game's memory (_host_world); players' economy still comes from state()."""
    entries, start, slices = _episode(episode_path, key)
    rows = from_episode(episode_path, rows=entries)  # one read: projection, replay and comparison share these entries
    rows[0]["sources"].append({"kind": "capture"})
    frames = {f["slice"]: f for f in rows[1:]}
    real = container_factory is None
    check = real if check is None else check
    if real:
        from env.container import BridgeContainer as container_factory
    kwargs = {**protocol(start), **({"image": image} if image else {})}
    with container_factory(start["scenario_name"], start["seed"], **kwargs) as container:
        static, read_world = _host_world(container) if real else (None, None)
        last = {"walls": None}

        def capture(entry, states):
            frame = frames[entry["slice"]]
            world = frame_from_states(states)
            if read_world is not None:
                world.update(read_world())
                if world["walls"] != last["walls"]:  # as the live capture: walls only when changed
                    frame["walls"] = last["walls"] = world["walls"]
            frame.update(units=world["units"], buildings=world["buildings"], crew=world["crew"])
            for seat, values in world["players"].items():
                frame["players"].setdefault(seat, {}).update(values)
        _play_slices(entries, start, slices, container, capture)
        if check:
            from tempfile import TemporaryDirectory
            from .replay import compare
            with TemporaryDirectory() as directory:
                container.logs(directory)
                paths = list(Path(directory).rglob("episode-*.jsonl"))
                if len(paths) != 1:
                    raise ValueError("REPLAY-DIFF: expected exactly one canonical log")
                rows[0]["verdict"] = compare(entries, read_log(paths[0]), key, container.log_key)
            for s in slices:
                frames[s["slice"]]["fingerprint"] = s["fingerprint"]
    if static:
        rows[0]["static"] = static
    rows = _finish(rows)
    write_replay(rows, out_path)
    return rows


def _finish(rows):
    """Fill the header's type table (class, max HP seen) and army counts where units are known."""
    header, frames = rows[0], rows[1:]
    types = header["types"]
    for f in frames:
        army = {}
        for u in f.get("units") or []:
            info = types.setdefault(u[2], {"class": unit_class(u[2]), "max_hp": 0})
            info["max_hp"] = max(info["max_hp"], u[5] or 0)
            if info["class"] not in ("worker", "lord"):
                army[u[1]] = army.get(u[1], 0) + 1
        if f.get("units") is not None:
            for p in ("1", "2"):
                f["players"].setdefault(p, {})["army"] = army.get(int(p), 0)
    return rows


def write_replay(rows, path):
    Path(path).write_text("".join(json.dumps(r, separators=(",", ":")) + "\n" for r in rows), encoding="utf-8")


def agent_turns(rows, transcripts=()):
    """One entry per seat per turn: orders from the signed log; with transcripts (private, opt-in), the model's name,
    read counts and short excerpts of its reasoning, note and reply. Tool results and prompts are never copied."""
    turns = {}
    for f in rows[1:]:
        for c in f.get("commands") or []:
            turn = turns.setdefault((f["slice"], c[0]), {"slice": f["slice"], "player": c[0], "orders": []})
            turn["orders"].append([c[1], c[2], c[3], c[4]])
    notes = {}
    for path in transcripts:
        for row in read_log(path):
            p, s = row.get("player"), row.get("slice")
            if p not in (1, 2) or type(s) is not int:
                continue
            turn = turns.setdefault((s, p), {"slice": s, "player": p, "orders": []})
            turn.update(turn=row.get("turn"), who=row.get("model"))
            for call in row.get("tool_calls") or []:
                name = (call.get("function") or {}).get("name")
                if name in _READ_ONLY_CMDS or name == "note":
                    turn.setdefault("reads", {})[name] = turn.get("reads", {}).get(name, 0) + 1
            text = (row.get("reasoning") or "").strip()
            if text:
                turn.setdefault("reasoning", []).append(text[:REASONING_CHARS] + ("…" if len(text) > REASONING_CHARS else ""))
            if (row.get("content") or "").strip():
                turn["said"] = row["content"].strip()[:REASONING_CHARS]
            if row.get("note") and row["note"] != notes.get(p):
                notes[p] = turn["note"] = row["note"][:REASONING_CHARS]
    return [turns[k] for k in sorted(turns)]


# ---- highlights

def _centroid(points):
    points = list(points)
    if not points:
        return None, None
    return round(sum(p[0] for p in points) / len(points)), round(sum(p[1] for p in points) / len(points))


def highlights(rows):
    """Deterministic bookmarks {slice, tick, kind, label, x, y, players} from replay rows (header first)."""
    header, frames = rows[0], rows[1:]
    types = header.get("types", {})
    sides = header.get("building_sides", {})
    cls = lambda name: types.get(name, {}).get("class") or unit_class(name)
    out, last = [], {}
    blood = False
    engines, walls, lord_runs, lord_seen = set(), {}, {}, False
    army_hist, gold_last, alerted = {}, {}, set()
    prev_units = prev_buildings = None

    def add(f, kind, label, x, y, players, cooldown_key=None):
        if cooldown_key is not None:
            if f["slice"] - last.get(cooldown_key, -10 ** 9) < COOLDOWN_SLICES:
                return None
            last[cooldown_key] = f["slice"]
        item = {"slice": f["slice"], "tick": f.get("tick"), "kind": kind, "label": label, "x": x, "y": y, "players": sorted(players)}
        out.append(item)
        return item

    for f in frames:
        units = None if f.get("units") is None else {u[0]: u for u in f["units"]}
        if units is not None and prev_units is not None:
            deaths = []
            for uid, u in sorted(prev_units.items()):
                now = units.get(uid)
                if cls(u[2]) != "worker" and (u[5] or 0) > 0 and (now is None or now[2] != u[2] or (now[5] or 0) <= 0):
                    deaths.append(u)
            if deaths and not blood:
                blood = True
                d = deaths[0]
                add(f, "first_blood", f"First blood: P{d[1]} {d[2]} falls", d[3], d[4], {d[1]})
            if len(deaths) >= CASUALTY_SPIKE:
                counts = {p: sum(d[1] == p for d in deaths) for p in (1, 2)}
                add(f, "casualties", f"{len(deaths)} units fall (P1 {counts[1]} · P2 {counts[2]})",
                    *_centroid((d[3], d[4]) for d in deaths), {d[1] for d in deaths}, "casualties")
            for uid, u in sorted(prev_units.items()):
                now = units.get(uid)
                if u[2] != "lord" or (u[5] or 0) <= 0:
                    continue
                full = types.get("lord", {}).get("max_hp") or u[5]
                if now is None or now[2] != "lord" or (now[5] or 0) <= 0:
                    add(f, "lord_kill", f"P{u[1]} lord killed", u[3], u[4], {u[1]})
                    lord_seen = True
                    continue
                hit = u[5] - now[5]
                run = lord_runs.get(u[1])
                if hit >= LORD_DAMAGE_FRAC * full:
                    if run is None:
                        run = lord_runs[u[1]] = {"item": add(f, "lord_damage", "", now[3], now[4], {u[1]}), "from": u[5]}
                    lost, first = (run["from"] - now[5]) / full, run["item"]["slice"]
                    span = f"slice {first}" if first == f["slice"] else f"slices {first}-{f['slice']}"
                    run["item"]["label"] = f"P{u[1]} lord loses {lost:.0%} HP in {span} (left {now[5] / full:.0%})"
                else:
                    lord_runs.pop(u[1], None)
        if units is not None:
            new = sorted((u for uid, u in units.items() if cls(u[2]) == "siege" and u[2] in ENGINE_NAMES.values() and uid not in engines),
                         key=lambda u: u[0])
            for p in (1, 2):
                mine = [u for u in new if u[1] == p]
                if mine:
                    names = sorted({u[2].replace("_", " ") for u in mine})
                    add(f, "siege", f"P{p} deploys {len(mine)} siege engine{'s' * (len(mine) > 1)}: {', '.join(names)}",
                        mine[0][3], mine[0][4], {p})
            engines |= {u[0] for u in new}
        # walls: a frame lists them only when they change; tiles now under a building of the owner are not a breach
        for owner, tiles in (f.get("walls") or {}).items():
            now = {tuple(t) for t in tiles}
            before = walls.get(owner)
            if before is not None:
                covered = set()
                for b in f.get("buildings") or []:
                    if str(b[1]) == owner:
                        side = sides.get(b[2], 3)
                        covered |= {(b[3] + dx, b[4] + dy) for dx in range(side) for dy in range(side)}
                lost = sorted(before - now - covered)
                if len(lost) >= BREACH_TILES:
                    add(f, "breach", f"P{owner} wall breached ({len(lost)} tile{'s' * (len(lost) > 1)})",
                        *_centroid(lost), {int(owner)}, ("breach", owner))
            walls[owner] = now
        buildings = None if f.get("buildings") is None else {b[0]: b for b in f["buildings"]}
        if buildings is not None and prev_buildings is not None:
            for bid, b in sorted(prev_buildings.items()):
                now = buildings.get(bid)
                if b[2] in GATES and (b[5] or 0) > 0 and (now is None or (now[5] or 0) <= 0):
                    add(f, "breach", f"P{b[1]} {b[2].replace('_', ' ')} destroyed", b[3], b[4], {b[1]}, ("breach", str(b[1])))
        if units is None:  # episode-only fallback: the referee's own damage alert
            for e in f.get("events", []):
                if e.get("type") == "match_alert" and e.get("text") == "Own lord damaged" and e.get("player") not in alerted:
                    alerted.add(e["player"])
                    add(f, "lord_damage", f"P{e['player']} lord under attack", None, None, {e["player"]})
        for p in (1, 2):
            seat = f.get("players", {}).get(str(p), {})
            hist = army_hist.setdefault(p, [])
            hist.append(seat.get("army"))
            then, now = (hist[-1 - ARMY_WINDOW] if len(hist) > ARMY_WINDOW else None), hist[-1]
            if then is not None and now is not None and now - then >= max(ARMY_SPIKE, ARMY_SPIKE_FRAC * then):
                mine = [(u[3], u[4]) for u in (units or {}).values() if u[1] == p and cls(u[2]) not in ("worker", "lord")]
                add(f, "army_spike", f"P{p} army +{now - then} to {now}", *_centroid(mine), {p}, ("army", p))
            gold = seat.get("gold")
            if gold is not None:
                if p in gold_last and abs(gold - gold_last[p]) >= GOLD_SWING:
                    delta = gold - gold_last[p]
                    add(f, "economy", f"P{p} gold {'+' if delta > 0 else '-'}{abs(delta):.0f} to {gold:.0f}", None, None, {p}, ("gold", p))
                gold_last[p] = gold
        if units is not None:
            prev_units = units
        if buildings is not None:
            prev_buildings = buildings
    final = next((f for f in reversed(frames) if f.get("match_over")), None)
    error = (header.get("outcome") or {}).get("status") == "error"
    if error and frames:
        final = {**frames[-1], "match_over": header["outcome"]}
    if final is not None:
        over = final["match_over"]
        winner = over.get("winner")
        loser_lord = next((u for u in final.get("units") or [] if u[2] == "lord" and winner in (1, 2) and u[1] == 3 - winner), None)
        x, y = (loser_lord[3], loser_lord[4]) if loser_lord else (None, None)
        if over.get("reason") == "lord dead" and winner in (1, 2) and not lord_seen:
            add(final, "lord_kill", f"P{3 - winner} lord killed", x, y, {3 - winner})
        if over.get("status") == "error":
            add(final, "match_end", "Match stopped: referee error", None, None, {1, 2})
        else:
            who = f"P{winner} wins" if winner in (1, 2) else "Draw"
            add(final, "match_end", f"Match over: {who} ({over.get('reason', 'ended')})", x, y, {winner} if winner in (1, 2) else {1, 2})
    out.sort(key=lambda h: (h["slice"], KIND_ORDER.index(h["kind"]), h["players"], h["label"]))
    return out


# ---- pages

def _json_for_html(value):
    """JSON that is safe inside <script type="application/json">: no '<', '>' or '&' can close or open a tag."""
    return (json.dumps(value, ensure_ascii=True, separators=(",", ":"))
            .replace("<", "\\u003c").replace(">", "\\u003e").replace("&", "\\u0026"))


def _fill(template, **values):
    return re.sub(r"__([A-Z]+)__", lambda m: values[m.group(1)] if m.group(1) in values else m.group(0), template)


def _load(source, trusted=False):
    """Replay rows to render. Every file, and any rows not marked trusted, go through _public_replay; trusted is only for
    rows this module just built from verified logs (build), and the CLI never sets it."""
    path = isinstance(source, (str, Path))
    rows = read_log(source) if path else source
    if not rows:
        raise ValueError("empty replay")
    if rows[0].get("kind") == "start":
        rows = from_episode(source)
    if rows[0].get("kind") != "header" or rows[0].get("format") != FORMAT:
        raise ValueError("not a replay file")
    if trusted and not path:  # only in-memory rows build just verified; a file is always projected
        return rows
    return _public_replay(rows, Path(source).name.removesuffix(".jsonl").removesuffix(".replay") if path else None)


def _link(href, label):
    return f'<a class="back" href="{html.escape(href)}">← {html.escape(label)}</a>'


_BASE_SEGMENT = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_-]{0,63}")  # a folder name: no dots, so no hosts, IPs or file names
_CLIPS = r'''<style>
.clipbtn{display:block;width:calc(100% - 20px);margin:0 10px 8px;text-align:left;font-size:11px;letter-spacing:.04em;text-transform:uppercase}
.clipbtn:before{content:"";display:inline-block;width:7px;height:7px;margin-right:7px;background:var(--hl)}
dialog.clip{max-width:min(92vw,980px);padding:0;border:1px solid var(--strong);border-radius:2px;background:var(--card);color:var(--ink)}
dialog.clip::backdrop{background:rgba(0,0,0,.6)}dialog.clip video,dialog.clip img{display:block;width:100%;height:auto;background:#000}
.cliphead{display:flex;justify-content:space-between;align-items:center;gap:12px;padding:8px 10px;font-size:12px}.clipnote{padding:6px 10px 9px;font-size:11px;color:var(--muted)}
</style><script id="clip-data" type="application/json">__DATA__</script><script>
'use strict';(function(){const D=JSON.parse(document.getElementById('clip-data').textContent),dlg=document.createElement('dialog');
const note=D.authenticated?'Real game footage, filmed from a replay that, by its capture report, matched the authenticated match log slice for slice.'
  :D.verdict!=='unauthenticated'?'Real game footage, filmed from a replay of the match log. The original log was not authenticated: the replay matched its records, not its signatures.'
  :'Real game footage, filmed from a replay with the verdict REPLAY-SAME (unauthenticated original). No signing key was retained, so the log\'s signatures were not checked: the replay matched its records, not its signatures.';
dlg.className='clip';dlg.setAttribute('aria-label','Game footage');document.body.append(dlg);dlg.addEventListener('close',()=>dlg.replaceChildren());
dlg.addEventListener('click',e=>{if(e.target===dlg)dlg.close()});dlg.addEventListener('keydown',e=>e.stopPropagation());
for(const c of D.clips){const [m,b]=markItems[c.mark]||[];if(!b)continue;
  const name=m.label+', slice '+m.slice,w=el('button','clipbtn','Watch Game Footage');w.type='button';w.setAttribute('aria-haspopup','dialog');w.setAttribute('aria-label','Watch game footage: '+name);
  w.onclick=()=>{const head=el('div','cliphead'),x=el('button','','Close');x.type='button';x.onclick=()=>dlg.close();head.append(el('span','',m.label+' · S'+m.slice),x);
    const still=typeof matchMedia==='function'&&matchMedia('(prefers-reduced-motion: reduce)').matches;let v,p=null;
    if(c.type.startsWith('video/')){v=document.createElement('video');v.muted=true;v.playsInline=true;v.autoplay=v.loop=!still;v.controls=true;v.preload='metadata';v.setAttribute('aria-label','Game footage: '+name);if(c.poster)v.poster=c.poster;v.src=c.src}
    else{v=document.createElement('img');v.alt='Game footage: '+name;
      // An animated image loops by itself: under reduced motion show the poster (or nothing) until the reader presses Play, and Stop puts it back.
      if(still){const rest=()=>{if(c.poster)v.src=c.poster;else v.removeAttribute('src')};rest();p=el('button','','Play footage');p.type='button';
        p.onclick=()=>{const on=p.textContent==='Play footage';if(on)v.src=c.src;else rest();p.textContent=on?'Stop footage':'Play footage'}}
      else v.src=c.src}
    v.width=c.width;v.height=c.height;dlg.replaceChildren(...[head,v,p,el('div','clipnote',note)].filter(Boolean));dlg.showModal()};
  b.after(w)}})();
</script>'''


def clips_base_url(base, *, explicit=True):
    """A clip media base as a relative URL prefix ("" or "a/b/"), checked before anything normalizes it: plain folder
    names only, with one leading ".." when given explicitly (a sibling media folder). Raises ValueError for anything
    else: absolute paths, //host, backslashes, schemes, percent escapes, queries, fragments, control characters."""
    if base is None or base in ("", "."):
        return ""
    if not isinstance(base, str) or len(base) > 400:
        raise ValueError("clip base must be a relative path")
    parts = (base[:-1] if base.endswith("/") else base).split("/")
    if explicit and len(parts) > 1 and parts[0] == "..":
        parts = parts[1:]
        prefix = "../"
    else:
        prefix = ""
    if not all(_BASE_SEGMENT.fullmatch(p) for p in parts):
        raise ValueError(f"clip base must be plain relative folder names{' (one leading ..)' if explicit else ''}, got {base!r}")
    return prefix + "/".join(parts) + "/"


# The page's provenance line, chosen from the clip manifest's replay verdict (never from text in the rows).
PROVENANCE = {
    "authenticated": "Authenticated: a replay matched the match log, whose signatures were checked with its key.",
    "unauthenticated": "Replay verdict: REPLAY-SAME (unauthenticated original). No signing key was retained for this "
                       "match log, so its signatures cannot be checked. The replay matched the log's records slice for "
                       "slice, not its signatures.",
    "unverified": "Unauthenticated: a replay matched the match log's records, but its signatures were not checked.",
    None: "Unauthenticated: no checked replay verdict accompanies this page.",
}


def page_clips(manifest, base, header, marks):
    """The clips of an eval.clips manifest that belong on this page, as relative URLs under `base` (a clips_base_url).
    The manifest is untrusted: it attaches only when its match, scenario and seed are the page's and its replay verdict
    is REPLAY-SAME (authenticated or not); a clip attaches to the one highlight with its kind, slice, target tile and
    players (all strictly typed; no match or several -> no card); every file name is derived from the page's match, the
    kind and the slice (with an allowed extension), and a clip whose manifest names another file is dropped. Entries
    naming one file (same kind and slice) must claim one highlight: identical repeats give one card, different claims
    give none. The log
    counts as authenticated only when the verdict is exactly "REPLAY-SAME", keyed is exactly true and authenticated, if
    present, is exactly true. Returns {"authenticated", "verdict", "clips"}, each clip bound to its highlight's index
    ("mark"); verdict is a PROVENANCE key: "authenticated", "unauthenticated" (authenticated absent or exactly false, and
    keyed is false or the verdict is REPLAY-SAME (unauthenticated original) with no keyed flag), "unverified" (any other unauthenticated REPLAY-SAME, e.g.
    conflicting flags: no claim about the key) or None (no usable verdict)."""
    from .clips import MEDIA, POSTERS, STEM, UNAUTHENTICATED, VERDICTS, clip_file
    data = json.loads(Path(manifest).read_text(encoding="utf-8")) if isinstance(manifest, (str, Path)) else manifest
    replay = data.get("replay") if isinstance(data, dict) else None
    match = header.get("match")
    if (not isinstance(replay, dict) or not isinstance(match, str) or not STEM.fullmatch(match) or data.get("match") != match
            or replay.get("scenario") != header.get("scenario") or type(replay.get("seed")) is not int
            or replay["seed"] != header.get("seed") or type(header.get("seed")) is not int
            or type(replay.get("verdict")) is not str or replay["verdict"] not in VERDICTS):
        return {"authenticated": False, "verdict": None, "clips": []}
    authenticated = (replay["verdict"] == "REPLAY-SAME" and replay.get("keyed") is True
                     and replay.get("authenticated", True) is True)
    keyless = (replay.get("authenticated", False) is False  # absent or exactly false: no conflicting claim
               and (replay.get("keyed") is False or (replay["verdict"] == UNAUTHENTICATED and "keyed" not in replay)))
    verdict = "authenticated" if authenticated else "unauthenticated" if keyless else "unverified"
    size = lambda v, d: v if type(v) is int and 0 < v <= 4096 else d  # noqa: E731
    out, groups = [], {}
    for c in data.get("clips") if isinstance(data.get("clips"), list) else []:
        if (not isinstance(c, dict) or c.get("kind") not in ("lord_kill", "breach", "lord_damage", "siege")
                or any(type(c.get(k)) is not int for k in ("slice", "x", "y")) or not isinstance(c.get("players"), list)
                or not c["players"] or any(type(p) is not int for p in c["players"])):
            continue
        groups.setdefault((c["kind"], c["slice"]), []).append(((c["kind"], c["slice"], c["x"], c["y"], sorted(c["players"])), c))
    for group in groups.values():  # one group per derived file name
        identity, c = group[0]
        if any(other != identity for other, _ in group):
            continue  # entries naming one file claim different highlights: none attaches
        hits = [i for i, m in enumerate(marks)
                if (m["kind"], m["slice"], m.get("x"), m.get("y"), sorted(m.get("players") or [])) == identity]
        if len(hits) != 1:
            continue
        media = c.get("media") if isinstance(c.get("media"), dict) else {}
        name = lambda ext: clip_file(match, c["kind"], c["slice"], ext)  # noqa: E731
        fmt = next((f for f in MEDIA if isinstance(media.get(f), dict) and media[f].get("src") == name(f)), None)
        if fmt is None:
            continue
        poster = next((name(e) for e in POSTERS if c.get("poster") == name(e)), None)
        out.append({"mark": hits[0], "type": MEDIA[fmt], "src": base + name(fmt),
                    "poster": base + poster if poster else None,
                    "width": size(media[fmt].get("width"), 640), "height": size(media[fmt].get("height"), 360)})
    return {"authenticated": authenticated, "verdict": verdict, "clips": out}


def render_match(source, out_path, *, title=None, transcripts=(), trusted=False, back=None, clips=None, clips_base=None):
    """Write one spectator page. transcripts: private model transcripts to excerpt; leave empty to carry orders only.
    trusted: rows build just made from verified logs (internal; validated like any file otherwise). back: a relative
    href to the replay index (index sets it), shown above the title. clips: an eval.clips manifest path; matching
    highlight cards get a Watch Game Footage button linking the media at clips_base (a relative URL; by default the
    manifest's directory relative to the page, which must then be at or below the page's directory, so no local path
    leaks into a page). Without a manifest no footage is attached. Every page carries a provenance line under its title
    (PROVENANCE): authenticated, unauthenticated original, or no checked verdict, from the manifest's replay verdict."""
    rows = _load(source, trusted)
    header = rows[0]
    data = {"header": header, "frames": rows[1:], "highlights": highlights(rows), "agents": agent_turns(rows, transcripts)}
    attached, verdict = [], None
    if clips is not None:
        if clips_base is not None:
            base = clips_base_url(clips_base)
        else:  # the manifest's folder seen from the page: at or below it, so no local path leaks into a page
            base = Path(os.path.relpath(Path(clips).resolve().parent, Path(out_path).resolve().parent)).as_posix()
            if base == ".." or base.startswith("../"):
                raise ValueError("clip manifest is outside the page's directory: give clips_base, the media's URL from the page")
            base = clips_base_url(base, explicit=False)
        found = page_clips(clips, base, header, data["highlights"])
        attached = {"authenticated": found["authenticated"], "verdict": found["verdict"], "clips": found["clips"]} if found["clips"] else None
        verdict = found["verdict"]
    page = _fill(Path(__file__).with_name("replay_viewer.html").read_text(encoding="utf-8"),
                 TITLE=html.escape(title or unquote(header.get("match") or "") or "Stronghold replay"), DATA=_json_for_html(data),
                 BACK=_link(back, "All replays") if back else "",
                 PROVENANCE=f'<p class="prov" role="note">{html.escape(PROVENANCE[verdict])}</p>',
                 CLIPS=_fill(_CLIPS, DATA=_json_for_html(attached)) if attached else "")
    Path(out_path).write_text(page, encoding="utf-8")
    return data


def summarize(rows, href):
    header, frames = rows[0], rows[1:]
    marks = highlights(rows)
    outcome = header.get("outcome") or (frames[-1].get("match_over") if frames else None) or {}
    winner = outcome.get("winner")
    return {"href": quote(href), "match": unquote(header.get("match") or ""), "scenario": header.get("scenario"), "map": header.get("map"),
            "seats": header.get("seats", {}), "winner": winner,
            "outcome": ("error" if outcome.get("status") == "error" else f"P{winner} wins" if winner in (1, 2)
                        else "draw" if outcome else "unfinished"),
            "reason": outcome.get("reason"), "lord_kill": any(h["kind"] == "lord_kill" for h in marks),
            "slices": len(frames), "tick": frames[-1].get("tick") if frames else None, "highlights": len(marks)}


def _rejected(rejected, path, exc):
    """Record a file that could not be used: basename and error class only (messages can carry paths)."""
    rejected.append((Path(path).name, type(exc).__name__))


def home_href(href):
    """--home must be a same-site path such as ../: no scheme (javascript:, data:), host or //, backslash, whitespace or
    control character. Raises ValueError otherwise; argparse turns that into a usage error."""
    if not isinstance(href, str) or not href or any(c.isspace() or c == "\\" or ord(c) < 32 or ord(c) == 127 for c in href):
        raise ValueError(f"--home must be a relative path, got {href!r}")
    parts = urlsplit(href)
    if parts.scheme or parts.netloc or href.startswith("//"):
        raise ValueError(f"--home must be a relative path, got {href!r}")
    return href


def render_index(directory, transcripts=None, rejected=None, *, trusted=None, home=None, home_label="Home", clips=None,
                 clips_base=None):
    """Render a page per *.replay.jsonl in `directory` and an index.html listing them; a bad file is skipped and listed
    in `rejected`. transcripts: {replay stem: [transcript paths]} to excerpt (private, opt-in). trusted: {stem: rows}
    that build just made from MAC-verified logs (internal); every other file is validated. home: an href the index
    links back to (the page that hosts the library), labelled home_label. clips: a directory of <stem>.clips.json
    manifests (eval.clips) to attach to the matching pages."""
    directory = Path(directory)
    entries, rejected = [], [] if rejected is None else rejected
    for path in sorted(directory.glob("*.replay.jsonl")):
        stem = path.name.removesuffix(".replay.jsonl")
        try:
            rows = (trusted or {}).get(stem) or _load(path)
            manifest = Path(clips) / f"{stem}.clips.json" if clips else None
            render_match(rows, directory / f"{stem}.html", transcripts=(transcripts or {}).get(stem, ()), trusted=True,
                         back="index.html", clips=manifest if manifest and manifest.exists() else None, clips_base=clips_base)
            entries.append(summarize(rows, f"{stem}.html"))
        except Exception as exc:
            _rejected(rejected, path, exc)
    (directory / "index.html").write_text(_fill(_INDEX, DATA=_json_for_html(entries), HOME=_link(home_href(home), home_label) if home else ""),
                                          encoding="utf-8")
    return entries, rejected


def _is_episode(path):
    """True for an episode log, False for other JSONL, None when the first line is not a JSON object."""
    with Path(path).open(encoding="utf-8") as stream:
        first = stream.readline()
    try:
        return json.loads(first).get("kind") == "start"
    except (ValueError, AttributeError):
        return None


def build(source_dirs, out_dir, *, key=None, seats=None, include_transcripts=False, home=None, home_label="Home", clips=None,
          clips_base=None):
    """Convert every episode in source_dirs (pairing <name>.jsonl telemetry with <name>.episode.jsonl) and render OUT_DIR.
    include_transcripts: excerpt <log>.p1/.p2.messages.jsonl reasoning into the pages (private; off by default)."""
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    transcripts, rejected, made = {}, [], {}
    for path in sorted(p for d in map(Path, source_dirs) for p in d.glob("*.jsonl")):
        source_dir = path.parent
        if path.name in ("results.jsonl", "spend.jsonl", "usage.jsonl") or path.name.endswith((".messages.jsonl", ".replay.jsonl")):
            continue
        stem = path.name.removesuffix(".jsonl").removesuffix(".episode")
        try:
            kind = _is_episode(path)
            if kind is None:
                raise ValueError("not JSONL")
            if not kind:
                continue  # telemetry, paired below with its episode
            telemetry, capture, rows = source_dir / f"{stem}.jsonl", source_dir / f"{stem}.replay.jsonl", None
            if capture.exists():
                try:
                    rows = from_capture(capture, path, key=key, seats=seats)
                except Exception:  # a torn or bad capture costs the world view, not the match; a bad MAC still raises below
                    rows = None
            rows = rows or (from_telemetry(telemetry, path, key=key, seats=seats) if telemetry != path and telemetry.exists() and _is_episode(telemetry) is False
                            else from_episode(path, key=key, seats=seats))
            if key is None:  # unverified: the public projection applies to the replay file too, not only the pages
                rows = _public_replay(rows, stem)
            write_replay(rows, out_dir / f"{stem}.replay.jsonl")
            if key is not None:  # trusted only after a MAC check in this run; a keyless build is validated like render
                made[stem] = json.loads(json.dumps(rows))
        except Exception as exc:  # one bad file never stops the batch; a bad MAC is rejected, never downgraded
            # ponytail: deletes nothing, so pages left in OUT_DIR by an earlier build stay listed; build into a fresh dir.
            _rejected(rejected, path, exc)
            continue
        if include_transcripts:
            transcripts[stem] = [t for p in (1, 2) if (t := source_dir / f"{stem}.p{p}.messages.jsonl").exists()]
    return render_index(out_dir, transcripts, rejected, trusted=made, home=home, home_label=home_label, clips=clips, clips_base=clips_base)


_INDEX = r'''<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>Replays</title>
<script>try{document.documentElement.dataset.theme=localStorage.getItem("replay-theme")==="light"?"light":"dark"}catch(e){document.documentElement.dataset.theme="dark"}</script>
<style>
:root,:root[data-theme=dark]{--paper:#08090A;--card:#0E0F11;--hover:rgba(255,255,255,.04);--ink:#F7F8F8;--ink2:#C9CCD1;--muted:#8E939A;--rule:rgba(255,255,255,.09);--dot:rgba(255,255,255,.05);--p1:#7AB8FF;--p2:#FF6B81;--hl:#F2B33D;color-scheme:dark}
:root[data-theme=light]{--paper:#F3F1EC;--card:#FAF9F6;--hover:#FFFFFF;--ink:#1B1A17;--ink2:#3A3833;--muted:#66635C;--rule:#D9D5CC;--dot:#D9D5CC;--p1:#2A4FD1;--p2:#C13A24;--hl:#A86B00;color-scheme:light}
*{box-sizing:border-box}body{margin:0;background:var(--paper);color:var(--ink);font:14px/1.45 'Inter',system-ui,-apple-system,sans-serif;-webkit-font-smoothing:antialiased;
background-image:radial-gradient(var(--dot) 1px,transparent 1.2px);background-size:14px 14px}
.mono,.sub,th,td.m,td.n,.back,#theme{font-family:'JetBrains Mono',ui-monospace,"SF Mono",Menlo,Consolas,monospace}
main{max-width:1320px;margin:0 auto;padding:32px 20px}h1{font:600 30px/1.1 'Inter',system-ui,sans-serif;letter-spacing:-.03em;margin:0 0 4px}
.top{display:flex;justify-content:space-between;align-items:flex-start;gap:12px}.back{display:inline-block;color:var(--muted);font-size:12px;text-transform:uppercase;letter-spacing:.06em;text-decoration:none;margin-bottom:10px}.back:hover{color:var(--ink)}
#theme{font-size:11px;text-transform:uppercase;letter-spacing:.06em;background:var(--card);color:var(--ink);border:1px solid var(--rule);border-radius:2px;padding:4px 9px;cursor:pointer}#theme:hover{border-color:var(--muted)}
a:focus-visible,button:focus-visible,input:focus-visible,select:focus-visible{outline:2px solid var(--hl);outline-offset:2px}
.sub{color:var(--muted);font-size:12px;letter-spacing:.04em;text-transform:uppercase;margin-bottom:20px}
.filters{display:flex;flex-wrap:wrap;gap:10px;align-items:center;background:var(--card);border:1px solid var(--rule);padding:10px 12px;margin-bottom:14px}
input,select{font:inherit;background:var(--paper);border:1px solid var(--rule);color:var(--ink);padding:5px 8px;border-radius:2px}label{display:flex;gap:6px;align-items:center}
.scroll{overflow-x:auto;border:1px solid var(--rule)}table{width:100%;border-collapse:collapse;background:var(--card)}th,td{text-align:left;padding:9px 10px;border-bottom:1px solid var(--rule)}
th{font-size:11px;text-transform:uppercase;letter-spacing:.06em;color:var(--muted);font-weight:500}
td.m,td a{white-space:nowrap}td.m{font-size:12px;color:var(--ink2)}td.n{font-variant-numeric:tabular-nums}tr:hover td{background:var(--hover)}a{color:var(--ink);font-weight:600}
.chip{display:inline-block;width:9px;height:9px;margin-right:6px;vertical-align:baseline}.c1{background:var(--p1)}.c2{background:var(--p2)}
.kill{display:inline-block;width:8px;height:8px;background:var(--hl);transform:rotate(45deg);margin-right:6px}.empty{padding:20px;color:var(--muted)}
</style></head><body><main>__HOME__<div class="top"><h1>Replays</h1><button id="theme" type="button">Light theme</button></div><div class="sub" id="count"></div>
<div class="filters"><input id="q" type="search" placeholder="Player, bot or model" aria-label="Filter by player, bot or model">
<select id="map" aria-label="Map"><option value="">All maps</option></select>
<select id="outcome" aria-label="Outcome"><option value="">Any outcome</option><option>P1 wins</option><option>P2 wins</option><option>draw</option><option>unfinished</option><option>error</option></select>
<label><input id="kill" type="checkbox"> Lord killed</label></div>
<div class="scroll"><table><thead><tr><th>Match</th><th>Seat 1</th><th>Seat 2</th><th>Map</th><th>Outcome</th><th>Slices</th><th>Highlights</th></tr></thead><tbody id="rows"></tbody></table></div>
</main><script id="index-data" type="application/json">__DATA__</script><script>
const all=JSON.parse(document.getElementById('index-data').textContent),$=id=>document.getElementById(id);
for(const m of [...new Set(all.map(e=>e.map||'unknown'))].sort()){const o=document.createElement('option');o.value=o.textContent=m;$('map').append(o)}
function cell(tr,text,cls){const td=document.createElement('td');if(cls)td.className=cls;if(text instanceof Node)td.append(text);else td.textContent=text??'—';tr.append(td);return td}
function seat(p,name){const s=document.createElement('span'),c=document.createElement('i');c.className='chip c'+p;s.append(c,name||'—');return s}
function draw(){const q=$('q').value.trim().toLowerCase(),map=$('map').value,out=$('outcome').value,kill=$('kill').checked,body=$('rows');body.replaceChildren();
let n=0;for(const e of all){const seats=Object.values(e.seats||{}).join(' ').toLowerCase();if(q&&!seats.includes(q)&&!(e.match||'').toLowerCase().includes(q))continue;
if(map&&(e.map||'unknown')!==map)continue;if(out&&e.outcome!==out)continue;if(kill&&!e.lord_kill)continue;n++;
const tr=document.createElement('tr'),a=document.createElement('a');a.setAttribute('href',e.href);a.textContent=e.match;cell(tr,a);
cell(tr,seat(1,e.seats?.['1']));cell(tr,seat(2,e.seats?.['2']));cell(tr,e.map,'m');const o=document.createElement('span');if(e.lord_kill){const k=document.createElement('i');k.className='kill';k.title='Lord killed';o.append(k)}
o.append(e.outcome+(e.reason?' · '+e.reason:''));cell(tr,o);cell(tr,e.slices,'n');cell(tr,e.highlights,'n');body.append(tr)}
if(!n){const tr=document.createElement('tr'),td=cell(tr,'No replays match these filters.','empty');td.colSpan=7;body.append(tr)}
$('count').textContent=`${n} of ${all.length} matches`}
for(const id of ['q','map','outcome','kill'])$(id).addEventListener('input',draw);draw();
const root=document.documentElement,tb=$('theme'),show=()=>{tb.textContent=root.dataset.theme==='light'?'Dark theme':'Light theme'};show();
tb.onclick=()=>{root.dataset.theme=root.dataset.theme==='light'?'dark':'light';try{localStorage.setItem('replay-theme',root.dataset.theme)}catch(_){}show()};
</script></body></html>'''


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="action", required=True)
    for name in ("build", "convert", "render", "index", "capture"):
        p = sub.add_parser(name)
        p.add_argument("input", nargs="+" if name == "build" else None)
        if name != "index":
            p.add_argument("-o", "--output", required=True)
        if name in ("build", "convert", "capture"):
            p.add_argument("--key", help="HMAC key: verify the episode log first")
        if name in ("build", "convert"):
            p.add_argument("--p1", help="label for seat 1 where the logs do not name it")
            p.add_argument("--p2", help="label for seat 2 where the logs do not name it")
        if name in ("build", "index"):
            p.add_argument("--home", type=home_href, help="relative href the index links back to, e.g. ../ (the page hosting the library)")
            p.add_argument("--home-label", default="Home", help="text of that link")
        if name in ("build", "index", "render"):
            p.add_argument("--clips", help="eval.clips manifest (render) or a directory of <match>.clips.json (build, index): "
                           "link game footage from matching highlights")
            p.add_argument("--clips-base", help="URL of the clip media relative to the pages (default: the manifest's "
                           "directory, which must then be at or below the pages' directory)")
        if name == "build":
            p.add_argument("--include-transcripts", action="store_true",
                           help="excerpt model reasoning from <log>.p1/.p2.messages.jsonl into the pages (private)")
        if name == "convert":
            p.add_argument("--telemetry")
        if name == "capture":
            p.add_argument("--image", help="bridge image to replay on (default: $BENCH_IMAGE); use the log's original image")
    args = parser.parse_args(argv)
    seats = {p: v for p in ("1", "2") if (v := getattr(args, "p" + p, None))}
    if args.action in ("build", "index"):
        home = {"home": args.home, "home_label": args.home_label, "clips": args.clips, "clips_base": args.clips_base}
        entries, rejected = (build(args.input, args.output, key=args.key, seats=seats, include_transcripts=args.include_transcripts, **home)
                             if args.action == "build" else render_index(args.input, **home))
        for name, error in rejected:
            print(f"rejected {name}: {error}", file=sys.stderr)
        print(f"{len(entries)} replays -> {Path(args.output if args.action == 'build' else args.input) / 'index.html'}")
        return 1 if rejected else 0
    elif args.action == "convert":
        rows = (from_telemetry(args.telemetry, args.input, key=args.key, seats=seats) if args.telemetry
                else from_episode(args.input, key=args.key, seats=seats))
        write_replay(rows, args.output)
    elif args.action == "render":
        render_match(args.input, args.output, clips=args.clips, clips_base=args.clips_base)
    else:
        rows = capture_frames(args.input, args.output, key=args.key, image=args.image)
        print(f"capture: {rows[0]['verdict']} ({len(rows) - 1} slices) -> {args.output}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
