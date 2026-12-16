import html
import copy
import os
import json
import random
import re
import shutil
import subprocess

import pytest

from env.container import BridgeContainer
from eval import replay_viewer as rv
from eval.replay import replay_watch
from bridge.referee import Log


def write(path, rows):
    path.write_text("".join(json.dumps(row) + "\n" for row in rows))
    return path


def episode(path, scenario=None):
    return write(path, [
        {"kind": "start", "scenario": scenario or {}, "scenario_name": "pvp", "seed": 5},
        {"kind": "input", "seq": 1, "slice": 0, "player": 1, "cmd": "state", "args": {}},
        {"kind": "input", "seq": 2, "slice": 0, "player": 1, "cmd": "build", "args": {"x": 10, "y": 20, "building": "granary"}},
        {"kind": "submission", "slice": 0, "player": 1, "cmd": "build", "ok": False, "input_seq": 2, "stage": "submit",
         "error": "granary needs 5 wood; have 0"},
        {"kind": "input", "slice": 0, "player": 1, "cmd": "end_turn", "args": {}},
        {"kind": "input", "slice": 0, "player": 2, "cmd": "end_turn", "args": {}},
        {"kind": "event", "type": "month_end", "player": 1, "gold": 900.0, "population": 12, "popularity": 80, "army": 7, "enemy_army": 9},
        {"kind": "slice", "slice": 0, "tick": 10, "match_over": None},
        {"kind": "input", "seq": 9, "slice": 1, "player": 1, "cmd": "move", "args": {"unit_ids": [4, 5, 6], "x": 40, "y": 50}},
        {"kind": "command", "slice": 1, "player": 1, "cmd": "move", "ok": True, "input_seq": 9},
        {"kind": "input", "slice": 1, "player": 1, "cmd": "end_turn", "args": {}},
        {"kind": "input", "slice": 1, "player": 2, "cmd": "end_turn", "args": {}},
        {"kind": "event", "type": "match_alert", "player": 2, "text": "Own lord damaged", "seq": 77, "mac": "x"},
        {"kind": "slice", "slice": 1, "tick": 20, "match_over": {"winner": 1}},
        {"kind": "match_end", "outcome": {"winner": 1}},
    ])


def test_episode_and_telemetry_converters(tmp_path):
    rows = rv.from_episode(episode(tmp_path / "x.episode.jsonl", {"ai_seat": 2, "save": "map-a", "slice_ticks": 200}))
    header, frames = rows[0], rows[1:]
    assert header["format"] == rv.FORMAT and header["map"] == "map-a" and header["outcome"] == {"status": "finished", "winner": 1, "reason": "other"}
    assert header["seats"] == {"1": "seat 1", "2": "cpu"} and header["match"] == "x"
    assert [f["tick"] for f in frames] == [10, 20] and frames[0]["units"] is None
    assert frames[0]["commands"] == [[1, "build", {"x": 10, "y": 20, "building": "granary"}, False, "cannot afford"]]  # no state/end_turn
    assert frames[1]["commands"] == [[1, "move", {"unit_ids": 3, "x": 40, "y": 50}, True, None]]
    assert frames[0]["players"] == {"1": {"gold": 900.0, "population": 12, "popularity": 80, "army": 7}, "2": {"army": 9}}
    assert frames[1]["events"] == [{"type": "match_alert", "player": 2, "text": "Own lord damaged"}]
    telemetry = write(tmp_path / "x.jsonl", [
        {"slice": 0, "tick": None, "bot": {"gold_idle": [1500, 2]}, "units": [[3, 55, 1, 1, 2, 150000, 0, 1], [7, 24, 2, 5, 6, 10000, 0, 1], [8, 62, 2, 5, 7, 2500, 0, 1]],
         "b2": [[10, "keep", 9, 9, 0, 0]], "walls2": [[1, 1], [2, 1]]},
        {"slice": 1, "tick": None, "bot": {"gold_idle": [1400, 2]}, "units": [[3, 55, 1, 1, 2, 150000, 0, 1]], "b2": [], "walls2": [[2, 1], [1, 1]]},
        {"match_over": {"winner": 1}}])
    rows = rv.from_telemetry(telemetry, tmp_path / "x.episode.jsonl")
    header, frames = rows[0], rows[1:]
    assert frames[0]["units"] == [[3, 1, "lord", 1, 2, 150000], [7, 2, "spearman", 5, 6, 10000], [8, 2, "unit_62", 5, 7, 2500]]
    assert frames[0]["buildings"] == [[10, 2, "keep", 9, 9, 0, 0]]
    assert frames[0]["walls"] == {"2": [[1, 1], [2, 1]]} and "walls" not in frames[1]  # stored only on change
    assert frames[0]["players"]["1"]["gold"] == 1400 and frames[0]["players"]["2"]["army"] == 1  # worker not counted
    assert header["types"]["lord"] == {"class": "lord", "max_hp": 150000} and header["types"]["unit_62"]["class"] == "worker"
    assert [s["kind"] for s in header["sources"]] == ["episode", "telemetry"]
    out = tmp_path / "x.replay.jsonl"
    rv.write_replay(rows, out)
    assert [json.loads(line) for line in out.read_text().splitlines()] == json.loads(json.dumps(rows))
    loaded = rv._load(out)  # a file is validated: frames survive as built, the header's names come from this repo
    assert loaded[1:] == json.loads(json.dumps(rows[1:]))
    assert (loaded[0]["match"], loaded[0]["map"], loaded[0]["scenario"], loaded[0]["seats"]) == ("x", None, None, {"1": "seat 1", "2": "cpu"})
    assert loaded[0]["gaps"] == header["gaps"] and loaded[0]["types"] == header["types"]
    # league ids name the seats; seat 2 of a pair swaps them
    league = episode(tmp_path / "llm%3Aa-vs-bot%3Ab-s3-2.jsonl")
    assert rv.from_episode(league)[0]["seats"] == {"1": "bot:b", "2": "llm:a"}


CANARIES = ("CANARY-ARG", "CANARY-NESTED", "CANARY-ERR", "CANARY-EVENT", "/proc/43210", "build-host.example.internal")


def signed(path, key, *, outcome=None, slices=1, tamper=False, tail=""):
    """A real HMAC-chained log written with the referee's own Log class."""
    log = Log(path, key)
    log.write("start", scenario={"save": "map-a", "slice_ticks": 200}, scenario_name="pvp", seed=1, tick=0, scenario_sha256="x")
    for s in range(slices):
        seq = log.write("input", player=1, slice=s, cmd="build",
                        args={"building": "granary", "x": 5, "y": 6, "reasoning": "CANARY-ARG keep this secret",
                              "extra": {"note": "CANARY-NESTED plan"}, "unit_ids": ["CANARY-ARG"]})["seq"]
        log.write("submission", player=1, slice=s, cmd="build", input_seq=seq, stage="parse", ok=False,
                  error="unknown arguments: ['extra', 'reasoning'] CANARY-ERR")
        log.write("event", type="match_alert", player=1, tick=100, text="CANARY-EVENT at /proc/43210/mem")
        log.write("event", type="order_stalled", player=1, tick=100, reason="/proc/43210/mem", units=[3, 4], x=7, y=8, note="CANARY-EVENT")
        log.write("event", type="private_debug", player=1, detail="CANARY-EVENT")
        last = s == slices - 1 and outcome is not None and "error" not in outcome
        log.write("slice", slice=s, tick=200 * (s + 1), ticks_run=200, fingerprint="f", match_over=outcome if last else None)
    if outcome is not None:
        log.write("match_end", tick=200 * slices, outcome=outcome)
    log.close()
    if tamper:
        rows = path.read_text().splitlines()
        rows[1] = rows[1].replace('"x": 5', '"x": 6')
        path.write_text("\n".join(rows) + "\n")
    if tail:
        with path.open("a") as stream:
            stream.write(tail)
    return path


def outputs(directory):
    return {p.name: p.read_text() for p in directory.iterdir() if p.suffix in (".html", ".jsonl")}


def test_exports_drop_referee_diagnostics_and_unvalidated_arguments(tmp_path):
    src = tmp_path / "src"
    signed(src / "bad.error.jsonl", b"k", outcome={"error": "FileNotFoundError: [Errno 2] /proc/43210/mem on build-host.example.internal"})
    for argv in (["build", str(src), "-o", str(tmp_path / "out")], ["build", str(src), "-o", str(tmp_path / "keyed"), "--key", "k"]):
        assert rv.main(argv) == 0
        files = outputs(tmp_path / argv[3])
        assert set(files) == {"bad.error.replay.jsonl", "bad.error.html", "index.html"}
        for name, text in files.items():
            for canary in CANARIES:
                assert canary not in text, (name, canary)
    rows = rv._load(tmp_path / "out" / "bad.error.replay.jsonl")
    assert rows[0]["outcome"] == {"status": "error"}
    assert rows[1]["commands"] == [[1, "build", {"building": "granary", "x": 5, "y": 6}, False, "invalid arguments"]]
    assert rows[1]["events"] == [{"type": "match_alert", "player": 1, "tick": 100},
                                 {"type": "order_stalled", "player": 1, "tick": 100, "x": 7, "y": 8, "units": 2}]
    assert [h["label"] for h in rv.highlights(rows)] == ["Match stopped: referee error"]
    index = json.loads((tmp_path / "out" / "index.html").read_text().split('type="application/json">', 1)[1].split("</script>", 1)[0])
    assert index[0]["outcome"] == "error" and index[0]["reason"] is None


def test_build_reports_bad_files_and_keeps_going(tmp_path, capsys):
    src = tmp_path / "src"
    signed(src / "good.jsonl", b"k", outcome={"winner": 1, "reason": "lord dead"})
    signed(src / "torn.jsonl", b"k", tail='{"kind": "sli')
    signed(src / "tampered.jsonl", b"k", outcome={"winner": 2, "reason": "lord dead"}, tamper=True)
    (src / "junk.jsonl").write_text("not json\n")
    assert rv.main(["build", str(src), "-o", str(tmp_path / "out"), "--key", "k"]) == 1
    err = capsys.readouterr().err
    assert {line.split(":")[0] for line in err.splitlines()} == {"rejected torn.jsonl", "rejected tampered.jsonl", "rejected junk.jsonl"}
    assert str(tmp_path) not in err
    files = outputs(tmp_path / "out")
    assert set(files) == {"good.replay.jsonl", "good.html", "index.html"}
    assert '"href":"good.html"' in files["index.html"] and "tampered" not in files["index.html"]


def test_rejected_inputs_never_delete_outputs(tmp_path, capsys):
    # A torn telemetry companion must not remove its verified episode's replay, an unrelated bad file must not touch a
    # same-named page, and an output path that is a directory must not stop the batch.
    src, out = tmp_path / "src", tmp_path / "out"
    signed(src / "a.episode.jsonl", b"k", outcome={"winner": 1, "reason": "lord dead"})
    (src / "a.jsonl").write_text('{"slice": 0, "un')
    (src / "notes.jsonl").write_text("not json\n")
    (src / "b.jsonl").write_text("not json\n")
    signed(src / "z.jsonl", b"k", outcome={"winner": 2, "reason": "lord dead"})
    out.mkdir()
    (out / "notes.html").write_text("mine")
    (out / "b.html").mkdir()
    assert rv.main(["build", str(src), "-o", str(out), "--key", "k"]) == 1
    assert {line.split(":")[0] for line in capsys.readouterr().err.splitlines()} == {
        "rejected a.jsonl", "rejected notes.jsonl", "rejected b.jsonl"}
    assert (out / "notes.html").read_text() == "mine" and (out / "b.html").is_dir()
    for stem in ("a", "z"):
        assert (out / f"{stem}.replay.jsonl").exists() and (out / f"{stem}.html").exists()
    assert '"href":"a.html"' in (out / "index.html").read_text()


def test_order_arguments_keep_their_schema_type():
    assert rv.public_args("build", {"building": [3, 4], "x": [7], "y": 1.5}) == {}
    assert rv.public_args("build", {"building": "hovel", "x": 7, "y": 9}) == {"building": "hovel", "x": 7, "y": 9}
    assert rv.public_args("attack", {"unit_ids": [1, 2, 3], "target_id": 4}) == {"unit_ids": 3, "target_id": 4}


def crafted():
    p1 = [[i, 1, "spearman", 20, 20, 10000] for i in range(10, 20)]
    p2 = [[i, 2, "archer", 40 + i - 30, 40, 10000] for i in range(30, 40)]
    lords = [[1, 1, "lord", 10, 10, 150000], [2, 2, "lord", 50, 50, 150000]]
    walls = [[45, y] for y in range(40, 50)]
    frames, units = [], lords + p1 + p2
    for s in range(8):
        gold = 1600 if s == 7 else 1000
        f = {"kind": "frame", "slice": s, "tick": 200 * (s + 1), "players": {"1": {"gold": gold}, "2": {"gold": 1000}},
             "buildings": [], "commands": [], "events": [], "match_over": None}
        if s == 2:  # two simultaneous first deaths at different tiles: the lower id must win, whatever the input order
            units = [u for u in units if u[0] not in (30, 39)]
        if s == 3:
            units = [u for u in units if not 31 <= u[0] <= 36]
        if s == 4:
            units = units + [[100, 1, "battering_ram", 30, 30, 150000]]
        if s == 5:
            f["walls"] = {"2": [w for w in walls if w != [45, 45]]}
        if s == 6:
            units = [u[:5] + [140000] if u[0] == 2 else u for u in units]
        if s == 7:
            units = [u for u in units if u[0] != 2] + [[200 + i, 1, "spearman", 22, 22, 10000] for i in range(12)]
            f["match_over"] = {"winner": 1, "reason": "lord dead"}
        if s == 0:
            f["walls"] = {"2": walls}
        f["units"] = copy.deepcopy(units)
        frames.append(f)
    header = {"kind": "header", "format": rv.FORMAT, "match": "c", "types": {}, "building_sides": {}, "seats": {}, "outcome": None}
    return rv._finish([header, *frames])


def test_highlights_fire_once_each_and_are_deterministic():
    rows = crafted()
    marks = rv.highlights(rows)
    assert [(h["slice"], h["kind"]) for h in marks] == [
        (2, "first_blood"), (3, "casualties"), (4, "siege"), (5, "breach"), (6, "lord_damage"),
        (7, "lord_kill"), (7, "army_spike"), (7, "economy"), (7, "match_end")]
    assert set(marks[0]) == {"slice", "tick", "kind", "label", "x", "y", "players"}
    assert marks[0]["players"] == [2] and (marks[0]["x"], marks[0]["y"]) == (40, 40) and (marks[3]["x"], marks[3]["y"]) == (45, 45)
    assert marks[5]["label"] == "P2 lord killed" and (marks[5]["x"], marks[5]["y"]) == (50, 50)
    shuffled = copy.deepcopy(rows)
    for f in shuffled[1:]:
        random.Random(f["slice"]).shuffle(f["units"])
    reversed_rows = copy.deepcopy(rows)
    for f in reversed_rows[1:]:
        f["units"].reverse()
    assert rv.highlights(shuffled) == marks == rv.highlights(reversed_rows) == rv.highlights(copy.deepcopy(rows))
    # episode-only rows fall back to the referee's alert and the outcome
    episode_only = [{**rows[0]}, *[{**f, "units": None, "events": [{"type": "match_alert", "player": 2, "text": "Own lord damaged"}] * (f["slice"] == 3)} for f in rows[1:]]]
    kinds = [h["kind"] for h in rv.highlights(episode_only)]
    assert kinds.count("lord_damage") == 1 and kinds.count("lord_kill") == 1 and kinds[-1] == "match_end"


def test_page_escapes_embedded_data(tmp_path):
    rows = crafted()
    evil = "</script><script>alert(1)</script><!--"
    rows[0]["match"] = evil
    rows[1]["events"] = [{"type": "match_alert", "player": 1, "text": evil + " __DATA__ __TITLE__ &  "}]
    out = tmp_path / "page.html"
    data = rv.render_match(rows, out, trusted=True)  # even trusted rows are escaped; untrusted ones are validated too
    text = out.read_text()
    template = (rv.Path(rv.__file__).with_name("replay_viewer.html")).read_text()
    assert text.count("</script>") == template.count("</script>") and "<script>alert" not in text and "<!--" not in text
    assert "&lt;/script&gt;" in text  # the title is HTML-escaped
    embedded = text.split('<script id="replay-data" type="application/json">', 1)[1].split("</script>", 1)[0]
    assert json.loads(embedded) == json.loads(json.dumps(data))
    assert "http://" not in text and "https://" not in text and "<link" not in text


def test_index_lists_every_replay(tmp_path):
    rows = crafted()
    rv.write_replay(rows, tmp_path / "a%3Ab.replay.jsonl")
    other = copy.deepcopy(rows)
    other[0]["match"] = "draw"
    other[-1]["match_over"] = {"winner": None, "reason": "lord health"}
    other[-1]["units"] = other[-2]["units"]
    rv.write_replay(other, tmp_path / "draw.replay.jsonl")
    entries, rejected = rv.render_index(tmp_path)
    assert rejected == []
    assert [(e["href"], e["outcome"], e["lord_kill"]) for e in entries] == [("a%253Ab.html", "P1 wins", True), ("draw.html", "draw", False)]
    assert (tmp_path / "a%3Ab.html").exists() and (tmp_path / "draw.html").exists()
    index = (tmp_path / "index.html").read_text()
    assert '"href":"a%253Ab.html"' in index and '"href":"draw.html"' in index and 'id="kill"' in index


def test_cli_includes_transcript_text_only_with_the_flag(tmp_path):
    src = tmp_path / "src"
    src.mkdir()
    episode(src / "m.jsonl")
    for p in (1, 2):
        write(src / f"m.p{p}.messages.jsonl", [
            {"player": p, "slice": 0, "turn": 1, "model": f"mdl{p}", "reasoning": f"SHOWN-REASONING-P{p}", "content": f"SHOWN-SAID-P{p}",
             "note": f"SHOWN-NOTE-P{p}", "prompt": f"NEVER-PROMPT-P{p}", "messages": [{"role": "system", "content": f"NEVER-SYSTEM-P{p}"}],
             "api_key": f"NEVER-KEY-P{p}", "tool_calls": [{"function": {"name": "find_sites", "arguments": f"NEVER-ARGS-P{p}"}}],
             "tool_results": [{"result": f"NEVER-RESULT-P{p}"}]}])
    assert rv.main(["build", str(src), "-o", str(tmp_path / "plain")]) == 0
    for name, text in outputs(tmp_path / "plain").items():
        assert "SHOWN-" not in text and "NEVER-" not in text, name
    plain = json.loads((tmp_path / "plain" / "m.html").read_text().split('type="application/json">', 1)[1].split("</script>", 1)[0])
    assert plain["agents"] == [{"slice": 0, "player": 1, "orders": [["build", {"x": 10, "y": 20, "building": "granary"}, False, "cannot afford"]]},
                               {"slice": 1, "player": 1, "orders": [["move", {"unit_ids": 3, "x": 40, "y": 50}, True, None]]}]
    assert rv.main(["build", str(src), "-o", str(tmp_path / "private"), "--include-transcripts"]) == 0
    files = outputs(tmp_path / "private")
    for p in (1, 2):
        assert all(f"SHOWN-{k}-P{p}" in files["m.html"] for k in ("REASONING", "SAID", "NOTE"))
    for name, text in files.items():
        assert "NEVER-" not in text, name
    assert "SHOWN-" not in files["m.replay.jsonl"] and "SHOWN-" not in files["index.html"]


NODE_HARNESS = r"""
const fs = require('fs'), [page] = process.argv.slice(-1), html = fs.readFileSync(page, 'utf8');
const data = html.split('<script id="replay-data" type="application/json">')[1].split('</script>')[0];
const code = html.split('<script>').pop().split('</script>')[0];
const any = new Proxy(function () {}, {get: (t, k) => k === Symbol.toPrimitive ? () => 0 : k === Symbol.iterator ? undefined : any,
  apply: () => any, construct: () => any, set: () => true});
const frames = [];
globalThis.window = globalThis;
globalThis.devicePixelRatio = 1;
// page elements measure 600x600, so the map draws what lies in view (a 0x0 canvas culls every building)
const sized = new Proxy(function () {}, {get: (t, k) => k === 'width' || k === 'height' ? 600 : k === Symbol.toPrimitive ? () => 0 : k === Symbol.iterator ? undefined : sized,
  apply: () => sized, construct: () => any, set: () => true});
// the map, minimap, legend and a top-bar button get page-like boxes (px in the 600x600 map); the map's 2D context records
// every fillRect with its fill (a string colour, or 'pattern')
const RECTS = {map: [0, 0, 600, 600], mini: [420, 420, 590, 590], legend: [10, 560, 300, 590], zin: [520, 10, 550, 36], viewnote: [0, 0, 0, 0]}, fills = [];  // the owner note is hidden in God view
let fill = null;
const pen = new Proxy(function () {}, {get: (t, k) => k === 'fillRect' ? (x, y, w, h) => fills.push([x, y, w, h, typeof fill === "string" ? fill : "pattern"]) :
  k === "fillStyle" ? fill : k === Symbol.toPrimitive ? () => 0 : k === Symbol.iterator ? undefined : any,
  set: (t, k, v) => { if (k === "fillStyle") fill = v; return true }, apply: () => any});
const boxed = id => { const R = RECTS[id]; return new Proxy(function () {}, {get: (t, k) => k === 'getBoundingClientRect' ?
  () => ({left: R[0], top: R[1], right: R[2], bottom: R[3], width: R[2] - R[0], height: R[3] - R[1]}) :
  k === 'getContext' && id === 'map' ? () => pen : k === 'width' || k === 'height' ? 600 : k === Symbol.toPrimitive ? () => 0 :
  k === Symbol.iterator ? undefined : sized, apply: () => sized, construct: () => any, set: () => true}) };
globalThis.document = {getElementById: id => id === 'replay-data' ? {textContent: data} : RECTS[id] ? boxed(id) : sized, createElement: () => any,
  documentElement: {dataset: {theme: process.env.THEME}},
  querySelectorAll: () => [], addEventListener: () => {}};
globalThis.ResizeObserver = any; globalThis.Path2D = any; globalThis.DOMMatrix = any; globalThis.alert = () => {};
globalThis.localStorage = {getItem: k => k === 'replay-mode' ? process.env.MODE || null : null, setItem: () => {}};
globalThis.requestAnimationFrame = f => frames.push(f);
new Function(code)();
for (let i = 0; i < 3 && frames.length; i++) frames.shift()(1000 + 16 * i);
const r = window.__replay;
console.log(JSON.stringify({...r, keeps: r.keeps && r.keeps(), insets: r.insets && r.insets(), view: r.view && r.view(),
  backdrops: fills.filter(f => f[0] <= 0 && f[1] <= 0 && f[2] >= 600 && f[3] >= 600).map(f => f[4])}));
"""


@pytest.mark.skipif(shutil.which("node") is None, reason="node not installed")
@pytest.mark.parametrize("mode", ["iso", "2d"])  # 2.5D is the default; 2D is the remembered alternative
@pytest.mark.parametrize("slices", [0, 2])
def test_page_script_runs_with_and_without_slices(tmp_path, slices, mode):
    src = tmp_path / "src"
    signed(src / "m.jsonl", b"k", slices=slices)
    assert rv.main(["build", str(src), "-o", str(tmp_path / "out")]) == 0
    run = subprocess.run(["node", "-e", NODE_HARNESS, str(tmp_path / "out" / "m.html")], capture_output=True, text=True, timeout=60,
                         env={**os.environ, "MODE": mode})
    assert run.returncode == 0, run.stderr[-2000:]
    assert json.loads(run.stdout)["N"] == slices


def test_vnc_options():
    default = BridgeContainer(client_factory=lambda *args: None)
    assert default.vnc is False and default.vnc_port is None
    container = BridgeContainer(vnc=True, vnc_port=5901)
    assert container.vnc is True and container.vnc_port == 5901
    assert BridgeContainer(vnc=True).vnc_port > 0


def test_watch_and_capture(tmp_path, monkeypatch):
    calls, seen, delays = [], [], []

    class Player:
        def __init__(self, seat): self.seat = seat
        def _call(self, cmd, **args):
            calls.append((self.seat, cmd))
            if cmd == "build":
                raise ValueError("refused")
        def state(self): return {"gold": 100, "units": [{"id": self.seat, "owner": self.seat, "type": "lord", "x": 3, "y": 4, "hp": 99}], "buildings": []}
        def health(self): return {"ok": True}  # an image from before flush_order: arrival, like this unstamped log
        def close(self): pass

    class Container:
        def __init__(self, scenario, seed, **kwargs): calls.append((scenario, seed, kwargs))
        def __enter__(self): return self
        def __exit__(self, *args): pass
        def client(self, seat): return Player(seat)
    monkeypatch.setattr("time.sleep", delays.append)
    path = episode(tmp_path / "episode.jsonl")
    replay_watch(path, vnc_port=5901, slice_delay=2, start_slice=1, container_factory=Container, on_slice=lambda entry, states: seen.append(entry["slice"]))
    assert seen == [1] and delays == [2]
    assert calls[0] == ("pvp", 5, {"vnc": True, "vnc_port": 5901, "flush_order": "arrival", "admission": "arrival"})
    assert len([c for c in calls if len(c) == 2 and c[1] == "end_turn"]) == 4
    output = tmp_path / "frames.replay.jsonl"
    rv.capture_frames(path, output, container_factory=Container)
    rows = [json.loads(line) for line in output.read_text().splitlines()]
    assert rows[1]["players"]["1"]["gold"] == 100
    assert len(rows[1]["units"]) == 2 and rows[0]["types"]["lord"]["max_hp"] == 99


# ---- public rendering: off-map band, stockpile cells, theme

def inset_ground(band=52):
    """A 400 diamond whose map sits `band` tiles inside every row (non-land there, like Love Thy Neighbour), with a river
    reaching the west edge on row 200."""
    terrain, elevation = [], []
    for y in range(rv.MAP_SIZE):
        n = 2 * (y + 1) if y < 200 else 2 * (rv.MAP_SIZE - y)
        lo = (rv.MAP_SIZE - n) // 2
        row = [" "] * rv.MAP_SIZE
        for x in range(lo, lo + n):
            row[x] = "~" if x < lo + band or x >= lo + n - band or (y == 200 and x < lo + band + 18) else "."
        terrain.append("".join(row))
        elevation.append("".join("0" if c != " " else " " for c in row))
    return terrain, elevation


def test_the_off_map_band_never_renders_as_water(tmp_path):
    terrain, elevation = inset_ground()
    rows = crafted()
    rows[0]["static"] = {"terrain": terrain, "elevation": elevation}  # a capture made before the band had its own glyph
    rv.write_replay(rows, tmp_path / "old.replay.jsonl")
    assert rv.main(["render", str(tmp_path / "old.replay.jsonl"), "-o", str(tmp_path / "old.html")]) == 0
    page = (tmp_path / "old.html").read_text()
    static = json.loads(page.split('type="application/json">', 1)[1].split("</script>", 1)[0])["header"]["static"]
    ground = "".join(static["terrain"])
    assert ground.count("~") == 18  # only the river is water; it keeps every tile inside the playable map
    assert static["terrain"][200][:70] == " " * 52 + "~" * 18 and static["terrain"][100][99:99 + 202].strip() == "." * 98
    assert all(t == " " for r, e in zip(static["terrain"], static["elevation"]) for t, h in zip(r, e) if h == " ")
    assert rv._public_replay(rv.read_log(tmp_path / "old.replay.jsonl"))[0]["static"] == static  # idempotent


def test_an_all_padding_row_survives_the_band_rule_and_reprojection(tmp_path):
    terrain, elevation = inset_ground()
    terrain[0] = elevation[0] = " " * rv.MAP_SIZE  # valid: a row with no tiles at all
    rows = crafted()
    rows[0]["static"] = {"terrain": terrain, "elevation": elevation}
    once = rv._public_replay(rows)
    assert all(len(r) == rv.MAP_SIZE for r in once[0]["static"]["terrain"] + once[0]["static"]["elevation"])
    assert once[0]["static"]["terrain"][0] == " " * rv.MAP_SIZE and rv._public_replay(once)[0]["static"] == once[0]["static"]


@pytest.mark.parametrize("href", ["javascript:alert(1)", " JavaScript:alert(1)", "java\tscript:alert(1)", "JAVASCRIPT:x",
                                  "data:text/html,<script>alert(1)</script>", "//evil.example/", "https://evil.example/",
                                  "..\\x", "../\x00", "", "vbscript:x"])
@pytest.mark.parametrize("action", ["index", "build"])
def test_home_takes_only_a_same_site_path(tmp_path, href, action, capsys):
    rv.write_replay(crafted(), tmp_path / "m.replay.jsonl")
    args = [action, str(tmp_path)] + (["-o", str(tmp_path / "out")] if action == "build" else [])
    with pytest.raises(SystemExit) as exit_:
        rv.main(args + ["--home", href])
    assert exit_.value.code == 2 and not (tmp_path / "index.html").exists() and not (tmp_path / "out").exists()
    if href:  # the API takes an empty home as "no link"
        with pytest.raises(ValueError):
            rv.render_index(tmp_path, home=href)
    assert rv.home_href("../") == "../" and rv.home_href("/stronghold-bench/") == "/stronghold-bench/"


def test_alert_unit_tokens_are_unit_names_or_numbers():
    ok = ["Enemy soldier entered territory: id 7 type spearman", "Own soldier damaged: id 9 type 57"]
    bad = ["Own soldier damaged: id 9 type private_canary", "Own soldier damaged: id 9 type spearmanx"]
    assert all(rv.public_event({"type": "match_alert", "text": t})["text"] == t for t in ok)
    assert all("text" not in rv.public_event({"type": "match_alert", "text": t}) for t in bad)


@pytest.mark.skipif(shutil.which("node") is None, reason="node not installed")
@pytest.mark.parametrize("mode", ["iso", "2d"])
@pytest.mark.parametrize("theme", ["dark", "light"])
def test_stockpile_cells_draw_as_the_stockpile_not_as_wall(tmp_path, theme, mode):
    rows = crafted()
    block = [[x, y] for x in range(60, 65) for y in range(60, 65)]  # the fort scan lists each seat's stockpile block
    gate = [[x, y] for x in range(80, 85) for y in range(80, 85)]  # a gatehouse stays fortification
    below = [[x, 65] for x in range(60, 68)]  # a real wall right under the block (the Wolf's wall on y=250)
    # one placement is 4 records 3 tiles apart; a 5x5 drawn from each record would hide the wall below
    piles = [[5 + n, 2, "stockpile", 60 + dx, 60 + dy, 500, 500] for n, (dx, dy) in enumerate([(0, 0), (3, 0), (0, 3), (3, 3)])]
    for f in rows[1:]:
        f["buildings"] = piles + [[9, 2, "gatehouse", 80, 80, 1000, 1000]]
        if "walls" in f:
            f["walls"] = {"2": f["walls"]["2"] + block + gate + below}
    rv.write_replay(rows, tmp_path / "m.replay.jsonl")
    assert rv.main(["render", str(tmp_path / "m.replay.jsonl"), "-o", str(tmp_path / "m.html")]) == 0
    run = subprocess.run(["node", "-e", NODE_HARNESS, str(tmp_path / "m.html")], capture_output=True, text=True, timeout=60,
                         env={**os.environ, "THEME": theme, "MODE": mode})
    assert run.returncode == 0, run.stderr[-2000:]
    shown = json.loads(run.stdout)["walls"]
    assert shown[0] == 10 + 25 + 8 and shown[5] == 9 + 25 + 8  # ring, gatehouse and the wall below, never the stockpile's 25


def test_pages_default_to_a_dark_self_contained_theme_with_a_remembered_toggle(tmp_path):
    rv.write_replay(crafted(), tmp_path / "m.replay.jsonl")
    assert rv.main(["index", str(tmp_path), "--home", "../", "--home-label", "Stronghold Bench"]) == 0
    page, index = (tmp_path / "m.html").read_text(), (tmp_path / "index.html").read_text()
    for text in (page, index):
        assert ':root,:root[data-theme=dark]{--paper:#08090A' in text and ":root[data-theme=light]" in text
        assert '<button id="theme" type="button">' in text and 'localStorage.getItem("replay-theme")' in text
        assert "localStorage.setItem('replay-theme'" in text
        assert "'Inter',system-ui" in text and "'JetBrains Mono',ui-monospace" in text
        for external in ("http://", "https://", "@import", "@font-face", "url(", "<link"):
            assert external not in text
    assert '<a class="back" href="index.html">← All replays</a>' in page
    assert '<button data-tab="agents">Orders</button>' in page  # public bundles carry no reasoning
    assert '<a class="back" href="../">← Stronghold Bench</a>' in index


def test_projected_seats_keep_bot_names_and_drop_free_text(tmp_path):
    rows = crafted()
    rows[0]["seats"] = {"1": "rush", "2": "llm:some/model </script>"}
    rv.write_replay(rows, tmp_path / "m.replay.jsonl")
    assert rv._load(tmp_path / "m.replay.jsonl")[0]["seats"] == {"1": "rush", "2": "seat 2"}


@pytest.mark.skipif(shutil.which("node") is None, reason="node not installed")
def test_iso_fit_frames_both_castles_clear_of_the_overlays(tmp_path):
    # keeps far apart along the bottom of the map (Saladin's layout), each inside a wall ring: Fit must show both keeps
    # in full, clear of the minimap, legend and button bar, and paint off-map ground, never the bare page background
    rows = crafted()
    rows[0]["map_size"], rows[0]["building_sides"] = 400, {"keep": 7}
    ring = lambda cx, cy: [[x, y] for x in range(cx - 15, cx + 16) for y in range(cy - 15, cy + 16) if max(abs(x - cx), abs(y - cy)) == 15]
    for f in rows[1:]:
        f["buildings"] = [[1, 1, "keep", 180, 340, 1000, 1000], [2, 2, "keep", 300, 170, 1000, 1000]]
        for u in f["units"]:
            u[3], u[4] = (190, 330) if u[1] == 1 else (290, 180)
        if "walls" in f:
            f["walls"] = {"1": ring(183, 343), "2": ring(303, 173)}
    rv.write_replay(rows, tmp_path / "m.replay.jsonl")
    assert rv.main(["render", str(tmp_path / "m.replay.jsonl"), "-o", str(tmp_path / "m.html")]) == 0
    html = (tmp_path / "m.html").read_text()
    for theme in ("dark", "light"):
        run = subprocess.run(["node", "-e", NODE_HARNESS, str(tmp_path / "m.html")], capture_output=True, text=True, timeout=60,
                             env={**os.environ, "MODE": "iso", "THEME": theme})
        assert run.returncode == 0, run.stderr[-2000:]
        out = json.loads(run.stdout)
        w, h = out["view"]
        assert len(out["keeps"]) == 2 and {i[4] for i in out["insets"]} == {"mini", "legend", "zin"}
        for x0, y0, x1, y1 in out["keeps"]:
            assert 0 <= x0 < x1 <= w and 0 <= y0 < y1 <= h  # in full
            for a0, b0, a1, b1, _ in out["insets"]:
                assert x1 <= a0 or x0 >= a1 or y1 <= b0 or y0 >= b1  # clear of each overlay
        papers = set(re.findall(r"paper:'(#[0-9A-Fa-f]{6})'", html))
        assert len(papers) == 2 and out["backdrops"] and not papers & set(out["backdrops"])


# records every call and style write on the map's 2D context, then draws one paused slice in a chosen view, camera held
TRACE_HARNESS = r"""
const fs = require('fs'), [page] = process.argv.slice(-1), html = fs.readFileSync(page, 'utf8');
const data = html.split('<script id="replay-data" type="application/json">')[1].split('</script>')[0];
const code = html.split('<script>').pop().split('</script>')[0];
const any = new Proxy(function () {}, {get: (t, k) => k === Symbol.toPrimitive ? () => 0 : k === Symbol.iterator ? undefined : any,
  apply: () => any, construct: () => any, set: () => true});
const frames = [], trace = [], v = a => typeof a === 'number' ? Math.round(a * 100) / 100 : typeof a === 'string' ? a : typeof a;
globalThis.window = globalThis; globalThis.devicePixelRatio = 1;
const sized = new Proxy(function () {}, {get: (t, k) => k === 'width' || k === 'height' ? 600 : k === Symbol.toPrimitive ? () => 0 : k === Symbol.iterator ? undefined : sized,
  apply: () => sized, construct: () => any, set: () => true});
const pen = new Proxy({}, {get: (t, k) => typeof k === 'symbol' ? undefined : k === 'canvas' ? sized : (...a) => (trace.push([k, ...a.map(v)]), any),
  set: (t, k, x) => (trace.push(['=' + String(k), v(x)]), true)});
const map = new Proxy(function () {}, {get: (t, k) => k === 'getContext' ? () => pen : k === 'getBoundingClientRect' ?
  () => ({left: 0, top: 0, right: 600, bottom: 600, width: 600, height: 600}) : k === 'width' || k === 'height' ? 600 :
  k === Symbol.toPrimitive ? () => 0 : k === Symbol.iterator ? undefined : sized, apply: () => sized, construct: () => any, set: () => true});
globalThis.document = {getElementById: id => id === 'replay-data' ? {textContent: data} : id === 'map' ? map : sized, createElement: () => any,
  documentElement: {dataset: {theme: 'dark'}}, querySelectorAll: () => [], addEventListener: () => {}};
// Path2D records its geometry too (the 2D map batches unit glyphs into paths)
globalThis.ResizeObserver = any; globalThis.Path2D = function () { return new Proxy({}, {get: (t, k) => typeof k === 'symbol' ? undefined : (...a) => { trace.push(['path.' + k, ...a.map(v)]) }}) };
globalThis.DOMMatrix = any; globalThis.alert = () => {};
globalThis.localStorage = {getItem: k => k === 'replay-mode' ? process.env.MODE || 'iso' : null, setItem: () => {}};
globalThis.requestAnimationFrame = f => frames.push(f);
new Function(code)();
for (let i = 0; i < 3 && frames.length; i++) frames.shift()(1000);
const r = window.__replay, out = {};
const [lx, ly] = (process.env.LOOK || '30,30').split(',').map(Number);
for (const spec of (process.env.VIEWS || '1,god').split(',')) { const [view, at] = spec.split('@'); r.seek(+(at ?? process.env.SLICE), view); r.look(lx, ly, +(process.env.ZOOM || 24)); trace.length = 0; frames.shift()(2000); out[spec] = trace.slice() }
console.log(JSON.stringify(out));
"""


@pytest.mark.skipif(shutil.which("node") is None, reason="node not installed")
def test_iso_player_view_ignores_hidden_enemy_structures(tmp_path):
    # a P1 ram beside a P2 gatehouse that loses health, with P2 walls at its side: P1's view must draw exactly the same
    # whether that gate loses health, keeps it, or there are no P2 structures at all (no aim, impact flash or occlusion ring)
    def build(gate_hp, p2):
        rows = crafted()
        rows[0]["map_size"], rows[0]["building_sides"] = 100, {"large_gatehouse": 5}
        for f in rows[1:]:
            f["buildings"] = [[60, 2, "large_gatehouse", 28, 32, 1000 if f["slice"] < 5 else gate_hp, 1000]] if p2 else []
            if "walls" in f:
                f["walls"] = {"2": [[x, 32] for x in range(34, 40)]} if p2 else {}
        name = f"m{gate_hp}{p2}"
        rv.write_replay(rows, tmp_path / f"{name}.replay.jsonl")
        assert rv.main(["render", str(tmp_path / f"{name}.replay.jsonl"), "-o", str(tmp_path / f"{name}.html")]) == 0
        run = subprocess.run(["node", "-e", TRACE_HARNESS, str(tmp_path / f"{name}.html")], capture_output=True, text=True,
                             timeout=60, env={**os.environ, "SLICE": "5"})
        assert run.returncode == 0, run.stderr[-2000:]
        return json.loads(run.stdout)

    hurt, kept, bare = build(950, True), build(1000, True), build(1000, False)
    assert hurt["1"] and hurt["1"] == kept["1"] == bare["1"]
    assert hurt["god"] != kept["god"]  # God view still shows the impact


def _trace(tmp_path, frames, name, slice_, look, views, mode="iso", zoom=24):
    header = {"kind": "header", "format": rv.FORMAT, "match": "c", "types": {}, "building_sides": {}, "seats": {},
              "outcome": None, "map_size": 256}
    rows = rv._finish([header, *frames])
    rv.write_replay(rows, tmp_path / f"{name}.replay.jsonl")
    assert rv.main(["render", str(tmp_path / f"{name}.replay.jsonl"), "-o", str(tmp_path / f"{name}.html")]) == 0
    run = subprocess.run(["node", "-e", TRACE_HARNESS, str(tmp_path / f"{name}.html")], capture_output=True, text=True, timeout=60,
                         env={**os.environ, "SLICE": str(slice_), "LOOK": look, "VIEWS": views, "MODE": mode, "ZOOM": str(zoom)})
    assert run.returncode == 0, run.stderr[-2000:]
    return json.loads(run.stdout)


@pytest.mark.skipif(shutil.which("node") is None, reason="node not installed")
@pytest.mark.parametrize("own", [1, 2])
@pytest.mark.parametrize("case", ["breach_after_enemy_ruin", "own_building_reuses_enemy_id", "enemy_wall_on_own_rubble",
                                  "enemy_building_over_own_wall"])
def test_iso_player_view_rubble_and_walls_ignore_the_hidden_seat(tmp_path, own, case):
    # each case draws the viewer's own wall, rubble or building at slice 3 beside something of the hidden seat's; the
    # viewer's 2.5D map must not change when only the hidden seat's structure (or its health) changes
    enemy, lord = 3 - own, [1, own, "lord", 190, 190, 100]

    def frames(variant):
        out = []
        for s in range(4):
            b, w = [], {str(own): [], str(enemy): []}
            if case == "breach_after_enemy_ruin":  # hidden granary dies at slice 1; own wall stands at slice 2 only
                if s == 0:
                    b.append([60, enemy, "granary", 200, 200, 250 if variant else 300, 300])
                if s == 2:
                    w[str(own)] = [[201, 201]]
            elif case == "own_building_reuses_enemy_id":  # hidden granary 60 dies; own granary 60 appears later
                if s == 0:
                    b.append([60, enemy, "granary", 200, 200, 250 if variant else 300, 300])
                if s >= 2:
                    b.append([60, own, "granary", 215, 215, 300, 300])
            elif case == "enemy_wall_on_own_rubble":  # own wall falls at slice 2; a hidden wall there falls at slice 3
                if s == 1:
                    w[str(own)] = [[201, 201]]
                if s == 2 and variant:
                    w[str(enemy)] = [[201, 201]]
            else:  # own wall throughout under a hidden granary, or no granary
                w[str(own)] = [[201, 201]]
                if variant:
                    b.append([60, enemy, "granary", 200, 200, 300, 300])
            out.append({"kind": "frame", "slice": s, "tick": 200 * (s + 1), "players": {}, "units": [lord], "buildings": b,
                        "walls": w, "commands": [], "events": [], "match_over": None})
        return out

    look = "216,216" if case == "own_building_reuses_enemy_id" else "201,201"
    a = _trace(tmp_path, frames(False), "a", 3, look, str(own))
    b = _trace(tmp_path, frames(True), "b", 3, look, str(own))
    assert a[str(own)] and a[str(own)] == b[str(own)]


@pytest.mark.skipif(shutil.which("node") is None, reason="node not installed")
@pytest.mark.parametrize("own", [1, 2])
@pytest.mark.parametrize("mode", ["iso", "2d"])
@pytest.mark.parametrize("case", ["hidden_unit_takes_over_an_id", "hidden_unit_hands_over_an_id", "god_view_direction_of_a_hidden_id",
                                  "hidden_hp_sets_the_hit_threshold"])
def test_player_view_units_never_borrow_a_hidden_units_identity(tmp_path, own, mode, case):
    # a unit is its owner and id: a hidden unit with a friendly unit's id never moves it, hits it or turns it, during
    # fractional playback or after a God-view draw, in either mode
    enemy, lord = 3 - own, [1, own, "lord", 190, 190, 100]
    if case == "god_view_direction_of_a_hidden_id" and mode == "2d":
        pytest.skip("2D draws no facing")

    def frames(variant):
        out = []
        for s in range(4):
            u = [lord]
            if case == "hidden_unit_takes_over_an_id":  # friendly archer 7 at slice 2, hidden archer 7 at slice 3
                if s == 2:
                    u.append([7, own, "archer", 200, 200, 100])
                if s == 3:
                    u.append([7, enemy, "archer", 208 if variant else 200, 200, 100])
            elif case == "hidden_unit_hands_over_an_id":  # hidden archer 7 at slice 2, friendly archer 7 at slice 3
                u.append([8, own, "archer", 192, 190, 100])
                if s == 2:
                    u.append([7, enemy, "archer", 210, 200, 50 if variant else 100])
                if s == 3:
                    u.append([7, own, "archer", 200, 200, 50])
            elif case == "hidden_hp_sets_the_hit_threshold":  # friendly archer loses 5 HP; a hidden archer has 50 or 60
                u.append([7, own, "archer", 200, 200, 45 if s == 3 else 50])
                u.append([8, enemy, "archer", 210, 210, 60 if variant else 50])
            else:  # hidden ram 7 moves in God view; a friendly ram 7 stands at slice 3
                if s == 0:
                    u.append([7, enemy, "battering_ram", 200, 200, 100])
                if s == 1:
                    u.append([7, enemy, "battering_ram", 205 if variant else 200, 200 if variant else 205, 100])
                if s == 3:
                    u.append([7, own, "battering_ram", 200, 200, 100])
            out.append({"kind": "frame", "slice": s, "tick": 200 * (s + 1), "players": {}, "units": u, "buildings": [],
                        "walls": {"1": [], "2": []}, "commands": [], "events": [], "match_over": None})
        return out

    views = {"hidden_unit_takes_over_an_id": f"{own}@2.5", "hidden_unit_hands_over_an_id": f"{own}@2.25",
             "god_view_direction_of_a_hidden_id": f"god@0.5,{own}@3", "hidden_hp_sets_the_hit_threshold": f"{own}@2.25"}[case]
    last = views.split(",")[-1]
    zoom = 2 if case == "hidden_hp_sets_the_hit_threshold" else 24  # far enough out that no archer health bar draws
    a = _trace(tmp_path, frames(False), "a", 0, "201,201", views, mode, zoom)
    b = _trace(tmp_path, frames(True), "b", 0, "201,201", views, mode, zoom)
    assert a[last] and a[last] == b[last]


MARKS = [{"kind": "lord_damage", "slice": 1, "tick": 20, "label": "P2 lord hit", "x": 30, "y": 40, "players": [2]},
         {"kind": "siege", "slice": 1, "tick": 20, "label": "P1 deploys a ram", "x": 50, "y": 60, "players": [1]},
         {"kind": "siege", "slice": 1, "tick": 20, "label": "P2 deploys a ram", "x": 70, "y": 80, "players": [2]}]


def clip_manifest(path, clips=None, **replay):
    """A manifest eval.clips would write for match x (the episode fixture: scenario pvp, seed 5)."""
    clips = clips if clips is not None else [{"kind": "lord_damage", "slice": 1, "x": 30, "y": 40, "players": [2],
                                              "poster": "x-lord-damage-s1.clip.png",
                                              "media": {"mp4": {"src": "x-lord-damage-s1.clip.mp4", "width": 640, "height": 388}}}]
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"format": 1, "match": "x", "clips": clips,
                                "replay": {"verdict": "REPLAY-SAME", "keyed": True, "scenario": "pvp", "seed": 5, **replay}}))
    return path


def no_prov(page):
    """A page without its provenance line (which names the manifest's verdict even when no footage attaches)."""
    return re.sub(rb'<p class="prov" role="note">[^<]*</p>', b"", page)


def clip_data(page):
    text = page.read_text()
    return json.loads(text.split('<script id="clip-data" type="application/json">', 1)[1].split("</script>", 1)[0]) if "clip-data" in text else None


@pytest.fixture
def marked(tmp_path, monkeypatch):
    """Rows of match x whose highlights carry target tiles, and the page without a manifest."""
    monkeypatch.setattr(rv, "highlights", lambda rows: MARKS)
    rows = rv.from_episode(episode(tmp_path / "x.episode.jsonl"))
    rv.render_match(rows, tmp_path / "plain.html", trusted=True)
    return rows


def test_clip_manifest_links_footage_only_when_attached(tmp_path, marked):
    plain = tmp_path / "plain.html"
    manifest = clip_manifest(tmp_path / "clips" / "x.clips.json", [{"slice": 9, "kind": "breach", "x": 1, "y": 1,
                                                                     "media": {"mp4": {"src": "x-breach-s9.clip.mp4"}}}])
    rv.render_match(marked, tmp_path / "unmatched.html", trusted=True, clips=manifest)
    unmatched = (tmp_path / "unmatched.html").read_text()  # no footage; only the provenance line names the verdict
    assert unmatched.replace(html.escape(rv.PROVENANCE["authenticated"]), html.escape(rv.PROVENANCE[None])) == plain.read_text()
    assert "clip-data" not in plain.read_text() and "clip-data" not in unmatched
    clip_manifest(manifest)
    page = tmp_path / "page.html"
    rv.render_match(marked, page, trusted=True, clips=manifest)
    assert clip_data(page) == {"authenticated": True, "verdict": "authenticated", "clips": [
        {"mark": 0, "type": "video/mp4", "src": "clips/x-lord-damage-s1.clip.mp4",
         "poster": "clips/x-lord-damage-s1.clip.png", "width": 640, "height": 388}]}  # relative to the page, bound to MARKS[0]
    assert "Watch Game Footage" in page.read_text()
    with pytest.raises(ValueError, match="outside the page's directory"):  # never a local path in a page
        rv.render_match(marked, tmp_path / "clips" / "deeper.html", trusted=True, clips=tmp_path / "x.clips.json")
    (tmp_path / "sub").mkdir()
    rv.render_match(marked, tmp_path / "sub" / "p.html", trusted=True, clips=manifest, clips_base="../media/game")
    assert '"src":"../media/game/x-lord-damage-s1.clip.mp4"' in (tmp_path / "sub" / "p.html").read_text()


def test_clip_base_is_checked_before_it_is_normalized(tmp_path, marked):
    manifest = clip_manifest(tmp_path / "clips" / "x.clips.json")
    for base in (str(tmp_path / "private"), "\\\\host.invalid\\media", "a\\b", "..", "../..", "../../private", "../a/../b",
                 "a/../../b", "%2e%2e/secret", "a%2Fb", "//host.invalid/a", "a?x=1", "a#frag", "a\nb", "a\x00b", "https://x/a",
                 "javascript:x", "alice@example.invalid", "192.0.2.3", "log.key", "a//b", " a"):  # Astra's repros and kin
        with pytest.raises(ValueError, match="clip base"):
            rv.render_match(marked, tmp_path / "p.html", trusted=True, clips=manifest, clips_base=base)
    for folder in ("\\\\host.invalid", "alice@example.invalid", "192.0.2.3"):  # an inferred base: a child folder's own name
        with pytest.raises(ValueError, match="clip base"):
            rv.render_match(marked, tmp_path / "p.html", trusted=True, clips=clip_manifest(tmp_path / folder / "x.clips.json"))
    rv.render_match(marked, tmp_path / "p.html", trusted=True, clips=manifest, clips_base="../game")
    assert clip_data(tmp_path / "p.html")["clips"][0]["src"] == "../game/x-lord-damage-s1.clip.mp4"


def test_clip_file_names_are_derived_never_copied(tmp_path, marked):
    plain = (tmp_path / "plain.html").read_bytes()
    page, manifest = tmp_path / "p.html", tmp_path / "clips" / "x.clips.json"
    for src in ("log.key", "192.0.2.3.mp4", "alice.local", "alice@example.invalid.mp4", "x-lord-damage-s1.mp4",
                "x-lord-damage-s1.clip.mp4?x", "../x-lord-damage-s1.clip.mp4", "y-lord-damage-s1.clip.mp4"):
        clip_manifest(manifest, [{"kind": "lord_damage", "slice": 1, "x": 30, "y": 40, "players": [2], "media": {"mp4": {"src": src}}}])
        rv.render_match(marked, page, trusted=True, clips=manifest)
        assert no_prov(page.read_bytes()) == no_prov(plain), src
    clip_manifest(manifest, [{"kind": "lord_damage", "slice": 1, "x": 30, "y": 40, "players": [2], "poster": "log.key",
                              "media": {"webm": {"src": "x-lord-damage-s1.clip.webm"}, "mp4": {"src": "log.key"}}}])
    rv.render_match(marked, page, trusted=True, clips=manifest)
    clip = clip_data(page)["clips"][0]
    assert (clip["type"], clip["src"], clip["poster"]) == ("video/webm", "clips/x-lord-damage-s1.clip.webm", None)
    assert "log.key" not in page.read_text()


def test_clip_attaches_only_to_its_own_match_and_highlight(tmp_path, marked):
    plain = (tmp_path / "plain.html").read_bytes()
    page, manifest = tmp_path / "p.html", tmp_path / "clips" / "x.clips.json"
    siege = lambda x, y, players=None: {"kind": "siege", "slice": 1, "x": x, "y": y, **({"players": players} if players else {}),  # noqa: E731
                                        "media": {"mp4": {"src": "x-siege-s1.clip.mp4"}}}
    for replay in ({"verdict": "REPLAY-DIFF"}, {"verdict": None}, {"scenario": "pvp-ltn-fast"}, {"seed": 6}, {"seed": "5"}):
        clip_manifest(manifest, **replay)
        rv.render_match(marked, page, trusted=True, clips=manifest)
        assert no_prov(page.read_bytes()) == no_prov(plain), replay
    for other in ({"match": "rush-vs-turtle-s1-1"}, {"match": None}):
        data = json.loads(clip_manifest(manifest).read_text())
        manifest.write_text(json.dumps({**data, **other}))
        rv.render_match(marked, page, trusted=True, clips=manifest)
        assert no_prov(page.read_bytes()) == no_prov(plain), other
    for clips in ([siege(138, 207, [1])], [siege(50, 60, [2])], [{**siege(30, 40, [1]), "kind": "lord_damage"}],
                  [siege(70, 80)]):  # another tile or player, or no player at all
        clip_manifest(manifest, clips)
        rv.render_match(marked, page, trusted=True, clips=manifest)
        assert no_prov(page.read_bytes()) == no_prov(plain), clips
    clip_manifest(manifest, [siege(70, 80, [2])])  # two deploys in one slice: P2's footage goes to P2's card only
    rv.render_match(marked, page, trusted=True, clips=manifest)
    assert [c["mark"] for c in clip_data(page)["clips"]] == [2]
    assert "markItems[c.mark]" in page.read_text()


def test_clip_dialog_says_when_the_original_was_not_authenticated(tmp_path, marked):
    page, manifest = tmp_path / "p.html", tmp_path / "clips" / "x.clips.json"
    for replay, authenticated in (({}, True), ({"authenticated": True}, True), ({"keyed": False}, False), ({"keyed": "yes"}, False),
                                  ({"keyed": "true"}, False), ({"keyed": 1}, False), ({"keyed": None}, False),
                                  ({"authenticated": False}, False), ({"authenticated": "false"}, False), ({"authenticated": 0}, False),
                                  ({"authenticated": None}, False), ({"authenticated": []}, False), ({"authenticated": {}}, False),
                                  ({"authenticated": "true"}, False), ({"authenticated": 1}, False),
                                  ({"keyed": False, "authenticated": True}, False), ({"verdict": "REPLAY-SAME", "keyed": "false"}, False),
                                  ({"verdict": "REPLAY-SAME (unauthenticated original)", "keyed": False}, False),
                                  ({"verdict": "REPLAY-SAME (unauthenticated original)"}, False)):
        clip_manifest(manifest, **replay)
        rv.render_match(marked, page, trusted=True, clips=manifest)
        assert clip_data(page)["authenticated"] is authenticated, replay
        assert "signed match log" not in page.read_text()


@pytest.mark.skipif(shutil.which("node") is None, reason="node not installed")
@pytest.mark.parametrize("replay, want", [
    ({}, "authenticated"), ({"keyed": False}, "unauthenticated"),
    ({"verdict": "REPLAY-SAME (unauthenticated original)", "keyed": False}, "unauthenticated"),
    ({"keyed": True, "authenticated": False}, "unverified"), ({"keyed": None}, "unverified"), ({"keyed": "false"}, "unverified"),
    ({"verdict": "REPLAY-SAME (unauthenticated original)", "keyed": True}, "unverified"),
    ({"keyed": False, "authenticated": True}, "unverified"), ({"keyed": False, "authenticated": "true"}, "unverified"),
    ({"keyed": False, "authenticated": None}, "unverified"), ({"keyed": False, "authenticated": False}, "unauthenticated")])
def test_only_a_keyless_manifest_claims_no_signing_key(tmp_path, marked, replay, want):
    """Astra PR #50: the page line and the opened dialog's note name REPLAY-SAME (unauthenticated original) and the
    missing key only when the manifest says so (keyed false, or that verdict with no keyed flag); conflicting flags
    get neutral wording."""
    manifest = clip_manifest(tmp_path / "clips" / "x.clips.json", [
        {"kind": "lord_damage", "slice": 1, "x": 30, "y": 40, "players": [2], "media": {"mp4": {"src": "x-lord-damage-s1.clip.mp4"}}}],
        **replay)
    rv.render_match(marked, tmp_path / "p.html", trusted=True, clips=manifest)
    page = (tmp_path / "p.html").read_text()
    assert f'<p class="prov" role="note">{html.escape(rv.PROVENANCE[want])}</p>' in page
    run = subprocess.run(["node", "-e", SHARED_HARNESS, str(tmp_path / "p.html")], capture_output=True, text=True, timeout=60,
                         env={**os.environ, "MODE": "iso"})
    assert run.returncode == 0, run.stderr[-2000:]
    [note] = json.loads(run.stdout)["notes"]
    keyless = "No signing key was retained" in note and "REPLAY-SAME (unauthenticated original)" in note
    assert keyless is (want == "unauthenticated") and ("authenticated match log" in note) is (want == "authenticated"), note
    assert ("No signing key" in rv.PROVENANCE[want]) is (want == "unauthenticated")


def test_clip_dialog_keeps_page_shortcuts_out_and_names_each_control(tmp_path, marked):
    page = tmp_path / "p.html"
    rv.render_match(marked, page, trusted=True, clips=clip_manifest(tmp_path / "clips" / "x.clips.json"))
    text = page.read_text()
    assert "dlg.addEventListener('keydown',e=>e.stopPropagation())" in text  # Space in the dialog no longer plays the replay
    assert "'Watch game footage: '+name" in text and "setAttribute('aria-label','Game footage: '+name)" in text


def test_clip_with_a_shared_tile_goes_to_exactly_one_card(tmp_path, monkeypatch):
    """Astra: P1 and P2 deploy a catapult on the same tile in one slice; P2's clip showed on both cards."""
    same = [{"kind": "siege", "slice": 1, "tick": 20, "label": "P1 deploys a catapult", "x": 11, "y": 12, "players": [1]},
            {"kind": "siege", "slice": 1, "tick": 20, "label": "P2 deploys a catapult", "x": 11, "y": 12, "players": [2]}]
    monkeypatch.setattr(rv, "highlights", lambda rows: same)
    rows = rv.from_episode(episode(tmp_path / "x.episode.jsonl"))
    page, manifest = tmp_path / "p.html", tmp_path / "clips" / "x.clips.json"
    clip = lambda **kw: {"kind": "siege", "slice": 1, "x": 11, "y": 12, "media": {"mp4": {"src": "x-siege-s1.clip.mp4"}}, **kw}  # noqa: E731
    for players, marks in (([2], [1]), ([1], [0]), ([True], []), (["2"], []), ([], []), (None, []), ([1, 2], [])):
        clip_manifest(manifest, [clip(players=players)] if players is not None else [clip()])
        rv.render_match(rows, page, trusted=True, clips=manifest)
        assert [c["mark"] for c in (clip_data(page) or {"clips": []})["clips"]] == marks, players
    same.append(dict(same[1]))  # the same identity twice: ambiguous, so neither card
    clip_manifest(manifest, [clip(players=[2])])
    rv.render_match(rows, page, trusted=True, clips=manifest)
    assert clip_data(page) is None
    same.pop()
    clip_manifest(manifest, [clip(players=[2]), clip(players=[2])])  # one card gets one button, however often it is listed
    rv.render_match(rows, page, trusted=True, clips=manifest)
    assert [c["mark"] for c in clip_data(page)["clips"]] == [1]


def test_entries_naming_one_file_must_claim_one_highlight(tmp_path, monkeypatch):
    """Astra delta 2: two entries for x-siege-s1 (P1's and P2's) put the same video on both players' cards, on one
    tile and on two."""
    rows = rv.from_episode(episode(tmp_path / "x.episode.jsonl"))
    page, manifest = tmp_path / "p.html", tmp_path / "clips" / "x.clips.json"
    clip = lambda **kw: {"kind": "siege", "slice": 1, "media": {"mp4": {"src": "x-siege-s1.clip.mp4"}}, **kw}  # noqa: E731
    for p2 in ((11, 12), (70, 80)):
        marks = [{"kind": "siege", "slice": 1, "tick": 20, "label": "P1 deploys a catapult", "x": 11, "y": 12, "players": [1]},
                 {"kind": "siege", "slice": 1, "tick": 20, "label": "P2 deploys a catapult", "x": p2[0], "y": p2[1], "players": [2]}]
        monkeypatch.setattr(rv, "highlights", lambda rows: marks)
        for entries in ([clip(x=11, y=12, players=[1]), clip(x=p2[0], y=p2[1], players=[2])],
                        [clip(x=p2[0], y=p2[1], players=[2]), clip(x=11, y=12, players=[1])]):  # order never picks a winner
            clip_manifest(manifest, entries)
            rv.render_match(rows, page, trusted=True, clips=manifest)
            assert clip_data(page) is None, (p2, entries)
        clip_manifest(manifest, [clip(x=p2[0], y=p2[1], players=[2])] * 2)  # identical repeats: one card, one button
        rv.render_match(rows, page, trusted=True, clips=manifest)
        assert [c["mark"] for c in clip_data(page)["clips"]] == [1]


# runs every classic script of a page in order in one shared global context (as a browser does), so the clip hook sees
# the renderer's `el` and `markItems`; records which mark button each footage button follows and what a click opens
SHARED_HARNESS = r"""
(() => {
const fs = require('fs'), vm = require('vm'), [page] = process.argv.slice(-1), html = fs.readFileSync(page, 'utf8');
const json = id => html.split('<script id="' + id + '" type="application/json">')[1].split('</script>')[0];
const scripts = [...html.matchAll(/<script>([\s\S]*?)<\/script>/g)].map(m => m[1]);
const any = new Proxy(function () {}, {get: (t, k) => k === Symbol.toPrimitive ? () => 0 : k === Symbol.iterator ? undefined : any,
  apply: () => any, construct: () => any, set: () => true});
const sized = new Proxy(function () {}, {get: (t, k) => k === 'width' || k === 'height' ? 600 : k === Symbol.toPrimitive ? () => 0 :
  k === Symbol.iterator ? undefined : sized, apply: () => sized, construct: () => any, set: () => true});
const afters = [], made = [];
class E {
  constructor(tag) { this.tagName = tag; this.children = []; this.attrs = {}; this.classList = {toggle() {}, add() {}, remove() {}} }
  append(...k) { this.children.push(...k) } after(w) { afters.push([this, w]) } setAttribute(k, v) { this.attrs[k] = v }
  addEventListener() {} replaceChildren(...k) { this.children = k } showModal() { this.open = true } close() { this.open = false }
  removeAttribute(k) { delete this[k]; delete this.attrs[k] }
}
const element = tag => { const e = new Proxy(new E(tag), {get: (t, k) => k in t ? t[k] : k === Symbol.toPrimitive ? () => 0 :
  k === Symbol.iterator ? undefined : any, set: (t, k, v) => { t[k] = v; return true }}); made.push(e); return e };
const frames = [];
globalThis.window = globalThis; globalThis.devicePixelRatio = 1;
globalThis.document = {getElementById: id => id === 'replay-data' || id === 'clip-data' ? {textContent: json(id)} : sized,
  createElement: element, body: {append() {}}, documentElement: {dataset: {}}, querySelectorAll: () => [], addEventListener: () => {}};
globalThis.ResizeObserver = any; globalThis.Path2D = any; globalThis.DOMMatrix = any; globalThis.alert = () => {};
globalThis.localStorage = {getItem: k => k === 'replay-mode' ? process.env.MODE : null, setItem: () => {}};
globalThis.requestAnimationFrame = f => frames.push(f);
// REDUCE unset: no matchMedia (an old browser); '1': the reduced-motion query matches; '0': it exists and does not match
if (process.env.REDUCE) globalThis.matchMedia = q => ({matches: process.env.REDUCE === '1' && /prefers-reduced-motion: reduce/.test(q)});
for (const code of scripts) vm.runInThisContext(code);
for (let i = 0; i < 3 && frames.length; i++) frames.shift()(1000 + 16 * i);
const buttons = vm.runInThisContext('markItems.map(([m, b]) => b)'), dialog = made.find(e => e.tagName === 'dialog');
const opened = afters.map(([b, w]) => { w.onclick(); return [buttons.indexOf(b), w.textContent, dialog.children[1].src, dialog.open] });
const motion = afters.map(([b, w]) => { w.onclick(); const v = dialog.children[1]; return [v.autoplay, v.loop] });
const held = afters.map(([b, w]) => { w.onclick(); const [, v, p] = dialog.children; const before = v.src === undefined ? null : v.src;
  if (!p || p.tagName !== 'button') return [v.tagName, before, null];
  p.onclick(); const on = v.src; p.onclick(); return [v.tagName, before, on, v.src === undefined ? null : v.src] });
const notes = afters.map(([b, w]) => { w.onclick(); const k = dialog.children; return k[k.length - 1].textContent });
console.log(JSON.stringify({ready: window.__replay.ready, scripts: scripts.length, opened, motion, held, notes,
  playing: vm.runInThisContext('playing'), slice: window.__replay.slice()}));
})();
"""


@pytest.mark.skipif(shutil.which("node") is None, reason="node not installed")
@pytest.mark.parametrize("mode", ["iso", "2d"])
def test_clip_hook_runs_with_the_renderer_in_one_context(tmp_path, marked, mode):
    manifest = clip_manifest(tmp_path / "clips" / "x.clips.json", [
        {"kind": "lord_damage", "slice": 1, "x": 30, "y": 40, "players": [2], "media": {"mp4": {"src": "x-lord-damage-s1.clip.mp4"}}},
        {"kind": "siege", "slice": 1, "x": 70, "y": 80, "players": [2], "media": {"mp4": {"src": "x-siege-s1.clip.mp4"}}}])
    rv.render_match(marked, tmp_path / "p.html", trusted=True, clips=manifest)
    run = subprocess.run(["node", "-e", SHARED_HARNESS, str(tmp_path / "p.html")], capture_output=True, text=True, timeout=60,
                         env={**os.environ, "MODE": mode})
    assert run.returncode == 0, run.stderr[-2000:]
    out = json.loads(run.stdout)
    assert out["ready"] is True and out["scripts"] == 3  # theme, renderer, then the clip hook
    assert out["opened"] == [[0, "Watch Game Footage", "clips/x-lord-damage-s1.clip.mp4", True],
                             [2, "Watch Game Footage", "clips/x-siege-s1.clip.mp4", True]]  # MARKS[0] and MARKS[2], in order


def test_malformed_manifest_fields_never_break_the_page(tmp_path, marked):
    plain = (tmp_path / "plain.html").read_bytes()
    page, manifest = tmp_path / "p.html", tmp_path / "clips" / "x.clips.json"
    for replay in ({"verdict": ["REPLAY-SAME"]}, {"verdict": {"a": 1}}, {"seed": True}, {"seed": 5.0}):
        clip_manifest(manifest, **replay)
        rv.render_match(marked, page, trusted=True, clips=manifest)
        assert no_prov(page.read_bytes()) == no_prov(plain), replay
    for bad in ({"x": [30]}, {"x": {"a": 1}}, {"slice": True}, {"x": 30.0}, {"players": [[2]]}):
        clip = {"kind": "lord_damage", "slice": 1, "x": 30, "y": 40, "players": [2],
                "media": {"mp4": {"src": "x-lord-damage-s1.clip.mp4"}}, **bad}
        clip_manifest(manifest, [clip])
        rv.render_match(marked, page, trusted=True, clips=manifest)
        assert no_prov(page.read_bytes()) == no_prov(plain), bad


def test_capture_checks_the_replay_and_stamps_fingerprints(tmp_path):
    """A keyless capture writes rows only when the replayed log matches, with each frame's signed fingerprint."""
    def log(path, key, fingerprint):
        out = Log(path, key.encode())
        out.write("start", scenario={"save": "map-a", "slice_ticks": 200}, scenario_name="pvp", seed=1, tick=0, scenario_sha256="x")
        for p in (1, 2):
            out.write("input", player=p, slice=0, cmd="end_turn", args={})
        out.write("slice", slice=0, tick=200, ticks_run=200, fingerprint=fingerprint, match_over={"winner": 1})
        out.write("match_end", tick=200, outcome={"winner": 1})
        out.close()
        return path

    class Player:
        def _call(self, cmd, **args): return {}
        def state(self): return {"units": [], "buildings": []}
        def health(self): return {"ok": True}
        def close(self): pass

    def factory(fingerprint):
        class Container:
            log_key = "replay-key"
            def __init__(self, scenario, seed, **kwargs): pass
            def __enter__(self): return self
            def __exit__(self, *args): pass
            def client(self, seat): return Player()
            def logs(self, directory): log(tmp_path / directory / "episode-r.jsonl", self.log_key, fingerprint)
        return Container
    original = log(tmp_path / "m.jsonl", "lost-key", "a" * 64)
    out = tmp_path / "m.replay.jsonl"
    rows = rv.capture_frames(original, out, container_factory=factory("a" * 64), check=True)
    assert rows[0]["verdict"] == "REPLAY-SAME (unauthenticated original)" and rows[1]["fingerprint"] == "a" * 64
    assert json.loads(out.read_text().splitlines()[1])["fingerprint"] == "a" * 64
    out.unlink()
    with pytest.raises(ValueError, match="REPLAY-DIFF: slice 0 fingerprint"):
        rv.capture_frames(original, out, container_factory=factory("b" * 64), check=True)
    assert not out.exists()


def test_capture_reads_the_episode_once(tmp_path, monkeypatch):
    """Swapping the file after capture starts (same length, opposite winner) changes nothing: the projection, the
    replayed inputs, the comparison and the fingerprints all come from the one read."""
    def log(path, key, winner, fingerprint):
        out = Log(path, key.encode())
        out.write("start", scenario={"save": "map-a", "slice_ticks": 200}, scenario_name="pvp", seed=1, tick=0, scenario_sha256="x")
        for p in (1, 2):
            out.write("input", player=p, slice=0, cmd="end_turn", args={})
        out.write("slice", slice=0, tick=200, ticks_run=200, fingerprint=fingerprint, match_over={"winner": winner, "reason": "lord dead"})
        out.write("match_end", tick=200, outcome={"winner": winner, "reason": "lord dead"})
        out.close()
        return path

    original = log(tmp_path / "m.jsonl", "lost-key", 1, "a" * 64)
    swapped = log(tmp_path / "swap.jsonl", "lost-key", 2, "b" * 64)
    assert len(original.read_bytes()) == len(swapped.read_bytes())

    class Player:
        def _call(self, cmd, **args): return {}
        def state(self): return {"units": [], "buildings": []}
        def health(self): return {"ok": True}
        def close(self): pass

    class Container:
        log_key = "replay-key"
        def __init__(self, scenario, seed, **kwargs): pass
        def __enter__(self): return self
        def __exit__(self, *args): pass
        def client(self, seat): return Player()
        def logs(self, directory): log(tmp_path / directory / "episode-r.jsonl", self.log_key, 1, "a" * 64)
    read = rv._episode

    def read_then_swap(path, key):
        result = read(path, key)
        original.write_bytes(swapped.read_bytes())  # the file changes right after capture has read it
        return result
    monkeypatch.setattr(rv, "_episode", read_then_swap)
    rows = rv.capture_frames(original, tmp_path / "m.replay.jsonl", container_factory=Container, check=True)
    assert rows[0]["outcome"]["winner"] == 1 and rows[0]["verdict"] == "REPLAY-SAME (unauthenticated original)"
    assert rows[1]["fingerprint"] == "a" * 64 and rows[1]["match_over"]["winner"] == 1


def test_capture_takes_the_world_from_game_memory_when_the_host_can_read_it(tmp_path, monkeypatch):
    """The match-over reply has no state: the memory reader still gives that slice's world, and walls only when changed."""
    import env.container
    path = episode(tmp_path / "episode.jsonl")
    walls = iter([{"1": [[1, 2]], "2": []}, {"1": [[1, 2]], "2": []}])
    world = lambda: {"units": [[7, 2, "lord", 70, 200, 1119]], "buildings": [], "crew": {}, "walls": next(walls)}  # noqa: E731
    monkeypatch.setattr(rv, "_host_world", lambda container: ({"terrain": None, "elevation": None}, world))

    class Player:
        def _call(self, cmd, **args):
            if cmd == "build":
                raise ValueError("refused")  # as the log's refusal
            return {"match_over": {"winner": 1}} if cmd == "end_turn" else {}
        def state(self): return {"gold": 5, "units": [], "buildings": []}
        def health(self): return {"ok": True}
        def close(self): pass

    class Container:
        def __init__(self, scenario, seed, **kwargs): assert kwargs["image"] == "crusader-base:old"
        def __enter__(self): return self
        def __exit__(self, *args): pass
        def client(self, seat): return Player()
    monkeypatch.setattr(env.container, "BridgeContainer", Container)
    rows = rv.capture_frames(path, tmp_path / "x.replay.jsonl", image="crusader-base:old", check=False)
    assert [f["units"] for f in rows[1:]] == [[[7, 2, "lord", 70, 200, 1119]]] * 2
    assert [("walls" in f) for f in rows[1:]] == [True, False]


@pytest.mark.skipif(shutil.which("node") is None, reason="node not installed")
def test_a_slice_deep_link_opens_that_slice(tmp_path):
    """page.html#s=N opens at signed slice N; an unknown slice or no hash stays at the start."""
    rows = crafted()
    rv.write_replay(rows, tmp_path / "m.replay.jsonl")
    assert rv.main(["render", str(tmp_path / "m.replay.jsonl"), "-o", str(tmp_path / "m.html")]) == 0
    probe = NODE_HARNESS.replace("backdrops:", "slice: r.slice(), backdrops:")
    assert probe != NODE_HARNESS
    target = rows[3]["slice"]
    assert target != rows[1]["slice"]
    start, other = rows[1]["slice"], rows[2]["slice"]
    assert len({start, other, target}) == 3

    def opened(first, then=None):
        """The slice shown after loading with hash `first`, and after a hashchange to `then` if given."""
        harness = ("globalThis.location = {hash: %s}; globalThis.addEventListener = (t, f) => { if (t === 'hashchange') "
                   "globalThis.__hc = f; };\n" % json.dumps(first)) + probe.replace(
            "slice: r.slice(),", "slice: r.slice(), after: %s ? (location.hash = %s, globalThis.__hc(), r.slice()) : null,"
            % (json.dumps(then is not None), json.dumps(then)))
        run = subprocess.run(["node", "-e", harness, str(tmp_path / "m.html")], capture_output=True, text=True, timeout=60,
                             env={**os.environ, "MODE": "iso"})
        assert run.returncode == 0, run.stderr[-2000:]
        out = json.loads(run.stdout)
        return out["slice"], out["after"]

    malformed = (f"#s={target}abc", f"#s={target}.5", f"#s={other}e6", f"#s=+{target}", f"#s= {target}", f"#s={target}#",
                 f"#s=0x{target}", "#s=", "#s=-1", "#s=9999")
    for hash_, want in ((f"#s={target}", target), (f"#x=1&s={target}", target), (f"#s={target}&y=2", target),
                        ("", start), *((h, start) for h in malformed)):
        assert opened(hash_)[0] == want, hash_
    # on a hashchange: a well-formed slice jumps there, a malformed one leaves the page where it is
    assert opened("", f"#s={target}") == (start, target)
    for hash_ in malformed:
        assert opened(f"#s={target}", hash_) == (target, target), hash_


def test_legacy_submissions_mark_their_adjacent_input_refused(tmp_path):
    """bench-v2 logs have no input_seq: a submission right after its seat's input answers it; exec rows stay unlinked."""
    out = Log(tmp_path / "m.jsonl", b"k")
    out.write("start", scenario={"save": "map-a", "slice_ticks": 200}, scenario_name="pvp", seed=1, tick=0, scenario_sha256="x")
    out.write("input", player=1, slice=0, cmd="build", args={"building": "granary", "x": 5, "y": 6})
    out.write("submission", player=1, slice=0, cmd="build", stage="submit", ok=False, error="cannot place granary at (5,6)")
    out.write("input", player=2, slice=0, cmd="recruit", args={"unit": "archer", "count": 2})
    out.write("submission", player=2, slice=0, cmd="recruit", stage="submit", ok=True, error=None)
    out.write("input", player=1, slice=0, cmd="build", args={"building": "hovel", "x": 9, "y": 9})
    out.write("input", player=2, slice=0, cmd="build", args={"building": "hovel", "x": 1, "y": 1})
    out.write("submission", player=1, slice=0, cmd="build", stage="submit", ok=False, error="not adjacent: never linked")
    out.write("command", player=2, slice=0, cmd="recruit", stage="exec", ok=False, error="failed in game")
    out.write("slice", slice=0, tick=200, ticks_run=200, fingerprint="f", match_over=None)
    out.close()
    commands = rv.from_episode(tmp_path / "m.jsonl")[1]["commands"]
    assert [(c[0], c[1], c[3], c[4]) for c in commands] == [
        (1, "build", False, "site blocked"), (2, "recruit", True, None), (1, "build", True, None), (2, "build", True, None)]


def test_a_gold_shortfall_is_cannot_afford():
    for error in ("100 wood cost 150 gold (15 per 10); you have 40 not yet spent", "5 spearman cost 100 gold; you have 3 not yet spent"):
        assert rv.refusal({"stage": "submit", "error": error}) == "cannot afford"


def test_every_page_states_its_provenance(tmp_path, marked):
    """A page names its log's authentication under the title: from the clip manifest's verdict, never from the rows."""
    line = lambda key: f'<p class="prov" role="note">{html.escape(rv.PROVENANCE[key])}</p>'  # noqa: E731
    assert "(unverified)" not in open(rv.__file__.replace(".py", ".html"), encoding="utf-8").read()  # the provenance line says it
    assert rv.PROVENANCE["unauthenticated"].startswith("Replay verdict: REPLAY-SAME (unauthenticated original). No signing key was retained")
    head = {"match": "x", "scenario": "pvp", "seed": 5}  # an external manifest with the keyless verdict and no keyed flag
    for keyed, want in (({}, "unauthenticated"), ({"keyed": True}, "unverified"), ({"keyed": False}, "unauthenticated"),
                        ({"authenticated": True}, "unverified"), ({"authenticated": False}, "unauthenticated")):
        found = rv.page_clips({"match": "x", "replay": {"verdict": "REPLAY-SAME (unauthenticated original)", "scenario": "pvp",
                                                         "seed": 5, **keyed}}, "", head, [])
        assert found["verdict"] == want and found["authenticated"] is False, keyed
    assert line(None) in (tmp_path / "plain.html").read_text()
    page, manifest = tmp_path / "p.html", tmp_path / "clips" / "x.clips.json"
    for replay, want in (({}, "authenticated"), ({"keyed": False}, "unauthenticated"),
                         ({"verdict": "REPLAY-SAME (unauthenticated original)", "keyed": False}, "unauthenticated"),
                         ({"keyed": True, "authenticated": False}, "unverified"),
                         ({"verdict": "REPLAY-DIFF"}, None), ({"seed": 6}, None)):
        for clips in (None, []):  # with footage attached, and a manifest with none
            clip_manifest(manifest, clips, **replay)
            rv.render_match(marked, page, trusted=True, clips=manifest)
            text = page.read_text()
            assert line(want) in text and sum(text.count(line(k)) for k in rv.PROVENANCE) == 1, (replay, clips)


def test_pages_guard_motion_behind_the_reduced_motion_query(tmp_path, marked):
    manifest = clip_manifest(tmp_path / "clips" / "x.clips.json", [
        {"kind": "lord_damage", "slice": 1, "x": 30, "y": 40, "players": [2], "media": {"mp4": {"src": "x-lord-damage-s1.clip.mp4"}}}])
    rv.render_match(marked, tmp_path / "m.html", trusted=True, clips=manifest)
    text = (tmp_path / "m.html").read_text()
    assert "v.autoplay=true" not in text and "v.loop=true" not in text  # footage never starts or loops unconditionally
    assert text.count("prefers-reduced-motion: reduce") == 2  # the water ripples and the footage dialog
    assert "const still=typeof matchMedia==='function'&&matchMedia('(prefers-reduced-motion: reduce)').matches" in text
    assert "v.autoplay=v.loop=!still" in text and "if(still){const rest=" in text  # video and animated image both held
    assert "if(kc<6||RM&&RM.matches)return;" in text


@pytest.mark.skipif(shutil.which("node") is None, reason="node not installed")
@pytest.mark.parametrize("reduce, footage", [(None, [True, True]), ("0", [True, True]), ("1", [False, False])])
def test_reduced_motion_stops_footage_autoplay_and_playback_starts_paused(tmp_path, marked, reduce, footage):
    manifest = clip_manifest(tmp_path / "clips" / "x.clips.json", [
        {"kind": "lord_damage", "slice": 1, "x": 30, "y": 40, "players": [2], "media": {"mp4": {"src": "x-lord-damage-s1.clip.mp4"}}}])
    rv.render_match(marked, tmp_path / "p.html", trusted=True, clips=manifest)
    env = {**os.environ, "MODE": "iso"}
    if reduce is not None:
        env["REDUCE"] = reduce
    run = subprocess.run(["node", "-e", SHARED_HARNESS, str(tmp_path / "p.html")], capture_output=True, text=True, timeout=60, env=env)
    assert run.returncode == 0, run.stderr[-2000:]
    out = json.loads(run.stdout)
    assert out["motion"] == [footage]  # [autoplay, loop] of the footage dialog's video
    assert out["playing"] is False and out["slice"] == 0  # a page never starts playing by itself, whatever the query says


@pytest.mark.skipif(shutil.which("node") is None, reason="node not installed")
@pytest.mark.parametrize("reduce", [None, "0", "1"])
def test_reduced_motion_holds_animated_image_footage_until_play(tmp_path, marked, reduce):
    """Astra PR #48: an animated WebP loops by itself, so under reduced motion the dialog opens without it and Play/Stop
    start and remove it; otherwise it opens straight away as before."""
    manifest = clip_manifest(tmp_path / "clips" / "x.clips.json", [
        {"kind": "lord_damage", "slice": 1, "x": 30, "y": 40, "players": [2],
         "media": {"webp": {"src": "x-lord-damage-s1.clip.webp", "width": 16, "height": 16}}}])
    rv.render_match(marked, tmp_path / "w.html", trusted=True, clips=manifest)
    env = {**os.environ, "MODE": "iso", **({"REDUCE": reduce} if reduce is not None else {})}
    run = subprocess.run(["node", "-e", SHARED_HARNESS, str(tmp_path / "w.html")], capture_output=True, text=True, timeout=60, env=env)
    assert run.returncode == 0, run.stderr[-2000:]
    src = "clips/x-lord-damage-s1.clip.webp"
    want = ["img", None, src, None] if reduce == "1" else ["img", src, None]
    assert json.loads(run.stdout)["held"] == [want]
