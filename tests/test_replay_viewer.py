import copy
import json
import random

from env.container import BridgeContainer
from eval import replay_viewer as rv
from eval.replay import replay_watch


def write(path, rows):
    path.write_text("".join(json.dumps(row) + "\n" for row in rows))
    return path


def episode(path, scenario=None):
    return write(path, [
        {"kind": "start", "scenario": scenario or {}, "scenario_name": "pvp", "seed": 5},
        {"kind": "input", "seq": 1, "slice": 0, "player": 1, "cmd": "state", "args": {}},
        {"kind": "input", "seq": 2, "slice": 0, "player": 1, "cmd": "build", "args": {"x": 10, "y": 20, "building": "farm"}},
        {"kind": "submission", "slice": 0, "player": 1, "cmd": "build", "ok": False, "input_seq": 2, "error": "no wood"},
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
    assert header["format"] == rv.FORMAT and header["map"] == "map-a" and header["outcome"] == {"winner": 1}
    assert header["seats"] == {"1": "seat 1", "2": "cpu"} and header["match"] == "x"
    assert [f["tick"] for f in frames] == [10, 20] and frames[0]["units"] is None
    assert frames[0]["commands"] == [[1, "build", {"x": 10, "y": 20, "building": "farm"}, False, "no wood"]]  # no state, no end_turn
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
    assert rv._load(out) == json.loads(json.dumps(rows))
    # league ids name the seats; seat 2 of a pair swaps them
    league = episode(tmp_path / "llm%3Aa-vs-bot%3Ab-s3-2.jsonl")
    assert rv.from_episode(league)[0]["seats"] == {"1": "bot:b", "2": "llm:a"}


def crafted():
    p1 = [[i, 1, "spearman", 20, 20, 10000] for i in range(10, 20)]
    p2 = [[i, 2, "archer", 40, 40, 10000] for i in range(30, 40)]
    lords = [[1, 1, "lord", 10, 10, 150000], [2, 2, "lord", 50, 50, 150000]]
    walls = [[45, y] for y in range(40, 50)]
    frames, units = [], lords + p1 + p2
    for s in range(8):
        gold = 1600 if s == 7 else 1000
        f = {"kind": "frame", "slice": s, "tick": 200 * (s + 1), "players": {"1": {"gold": gold}, "2": {"gold": 1000}},
             "buildings": [], "commands": [], "events": [], "match_over": None}
        if s == 2:
            units = [u for u in units if u[0] != 30]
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
    assert marks[0]["players"] == [2] and (marks[3]["x"], marks[3]["y"]) == (45, 45)
    assert marks[5]["label"] == "P2 lord killed" and (marks[5]["x"], marks[5]["y"]) == (50, 50)
    shuffled = copy.deepcopy(rows)
    for f in shuffled[1:]:
        random.Random(f["slice"]).shuffle(f["units"])
    assert rv.highlights(shuffled) == marks == rv.highlights(copy.deepcopy(rows))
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
    data = rv.render_match(rows, out)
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
    entries = rv.render_index(tmp_path)
    assert [(e["href"], e["outcome"], e["lord_kill"]) for e in entries] == [("a%253Ab.html", "P1 wins", True), ("draw.html", "draw", False)]
    assert (tmp_path / "a%3Ab.html").exists() and (tmp_path / "draw.html").exists()
    index = (tmp_path / "index.html").read_text()
    assert '"href":"a%253Ab.html"' in index and '"href":"draw.html"' in index and 'id="kill"' in index


def test_transcript_text_needs_the_opt_in(tmp_path):
    src = tmp_path / "src"
    src.mkdir()
    episode(src / "m.jsonl")
    write(src / "m.p1.messages.jsonl", [
        {"player": 1, "slice": 0, "turn": 1, "model": "mdl", "reasoning": "PRIVATE-REASONING-7731", "content": "PRIVATE-SAID-7731",
         "note": "PRIVATE-NOTE-7731", "tool_calls": [{"function": {"name": "find_sites", "arguments": "{}"}}],
         "tool_results": [{"result": "PRIVATE-RESULT-7731"}]}])
    rv.build([src], tmp_path / "plain")
    for path in (tmp_path / "plain").iterdir():
        assert "7731" not in path.read_text(), path.name
    plain = json.loads((tmp_path / "plain" / "m.html").read_text().split('type="application/json">', 1)[1].split("</script>", 1)[0])
    assert plain["agents"] == [{"slice": 0, "player": 1, "orders": [["build", {"x": 10, "y": 20, "building": "farm"}, False, "no wood"]]},
                               {"slice": 1, "player": 1, "orders": [["move", {"unit_ids": 3, "x": 40, "y": 50}, True, None]]}]
    rv.build([src], tmp_path / "private", include_transcripts=True)
    text = (tmp_path / "private" / "m.html").read_text()
    assert "PRIVATE-REASONING-7731" in text and "PRIVATE-NOTE-7731" in text and "PRIVATE-RESULT-7731" not in text
    assert "7731" not in (tmp_path / "private" / "m.replay.jsonl").read_text()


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
    assert calls[0] == ("pvp", 5, {"vnc": True, "vnc_port": 5901})
    assert len([c for c in calls if len(c) == 2 and c[1] == "end_turn"]) == 4
    output = tmp_path / "frames.replay.jsonl"
    rv.capture_frames(path, output, container_factory=Container)
    rows = [json.loads(line) for line in output.read_text().splitlines()]
    assert rows[1]["players"]["1"]["gold"] == 100
    assert len(rows[1]["units"]) == 2 and rows[0]["types"]["lord"]["max_hp"] == 99
