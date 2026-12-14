"""Live replay capture is on by default, inert and fail-open. Fixture worlds, fake model; no game, Docker or network."""
import array
import json
import os
import re
import socket
from types import SimpleNamespace as NS

import pytest
from starlette.testclient import TestClient

from bridge import memory, replay_capture
from bridge.referee import Log, MatchReferee
from bridge.server import create_app
from env import opponents
from eval import league
from eval import replay_viewer as rv

KEY = b"key-canary-5f1d"
CANARY = "CANARY-7c1e /proc/4242/mem worker-host.internal"


@pytest.fixture(autouse=True)
def _env(monkeypatch):
    """Tests pick capture explicitly; an operator's opt-out must not leak in. Client spans are #30's, not ours."""
    monkeypatch.delenv(replay_capture.CAPTURE_ENV, raising=False)
    monkeypatch.setenv(opponents.TIMING_CAPTURE_ENV, "0")


class World:
    """A paused two-seat game: per-seat state() with lords, an engine crew and a keep each; the match ends at tick 30."""

    def __init__(self, outcome=None, fail_at=None):
        self.tick, self.budget, self.events = 0, 600, []
        self.outcome = outcome or {"winner": 1, "reason": "lord dead"}
        self.fail_at = fail_at

    def state(self, player):
        units = [{"id": 1, "type": "lord", "owner": 1, "x": 10, "y": 10, "hp": 100},
                 {"id": 2, "type": "lord", "owner": 2, "x": 90, "y": 90, "hp": 100 - self.tick},
                 {"id": 3, "type": "catapult", "owner": 1, "x": 12, "y": 12, "hp": 50,
                  **({"crew": 2, "max_crew": 4} if player == 1 else {})}]
        return {"tick": self.tick, "gold": 100 + player, "popularity": 50, "population": 10, "housing": 12, "tax": 0,
                "rations": "normal", "idle_peasants": 3, "stock": {"gold": 100}, "units": units,
                "buildings": [{"id": 10 + player, "type": "keep", "x": 10, "y": 10, "hp": 0, "max_hp": 0}]}

    def match_result(self):
        return dict(self.outcome) if self.tick >= 30 else None

    def flush_deferred_effects(self):
        if self.fail_at is not None and self.tick >= self.fail_at:
            raise OSError(CANARY)

    def advance_observed(self, ticks, observe):
        for _ in range(ticks):
            self.tick += 1
            if observe():
                break

    def build(self, building, x, y, player):
        return {}

    def look(self, x, y, player):
        return {"x": x, "y": y}


def play(root, *, fault=None, world=None):
    """An LLM seat 1 against the AI seat through the HTTP referee with a real meter, until the match ends."""
    root.mkdir(parents=True)
    ref = MatchReferee(world or World(), {"ai_seat": 2, "slice_ticks": 10, "alert_min_ticks": 5, "scenario_name": "fixture"},
                       1, KEY, root)
    ref.player = lambda request: {"a": 1}.get(request.headers.get("seat"))
    if fault:
        fault(ref)
    meter = league.BudgetMeter(root / "spend.jsonl", budget=10, prices={"m": [1, 1]})
    requests, replies = [], []

    def create(**kwargs):
        requests.append(json.dumps(kwargs, sort_keys=True, default=str))
        batch = [("look", '{"x":3,"y":4}'), ("build", json.dumps({"building": "hovel", "x": 20, "y": 20, "note": CANARY})),
                 ("build", '{"building":"hovel","x":20,"y":20}'), ("end_turn", "{}")]
        calls = [NS(id=f"c{i}", function=NS(name=n, arguments=a)) for i, (n, a) in enumerate(batch)]
        usage = NS(prompt_tokens=100, completion_tokens=20, cost=None, prompt_tokens_details=None, model_extra={})
        return NS(id="gen", choices=[NS(message=NS(content="reasoning " + CANARY, tool_calls=calls, model_extra={}),
                                        finish_reason="tool_calls")], usage=usage)

    transcript = root / "m.p1.messages.jsonl"
    bot = opponents.LLMOpponent("m", client=NS(chat=NS(completions=NS(create=create))), player=1, meter=meter,
                                match_id="m", transcript_path=transcript)
    with TestClient(create_app(ref)) as http:
        def dispatch(cmd, **args):
            response = http.post("/api/" + cmd, headers={"seat": "a"}, json=args)
            replies.append((response.status_code, response.content))
            return response.json()

        for _ in range(5):
            bot.step(NS(state=lambda: dispatch("state"), _call=dispatch))
            result = dispatch("end_turn")
            bot.resolved(result)
            if result.get("match_over") or "error" in result:
                break
    ref.log.close()
    if ref.capture is not None:
        ref.capture.close()
    # Ledger and transcript rows carry wall-clock fields that differ between any two runs, capture or not.
    ts = lambda b: re.sub(rb'"(ts|elapsed_ms)": ("[^"]*"|[0-9.e+-]+)', rb'"\1": 0', b)
    artifacts = dict(requests=requests, replies=replies, signed=ref.log.path.read_bytes(),
                     ledgers={k: ts((root / f"{k}.jsonl").read_bytes()) for k in ("spend", "usage")},
                     transcript=ts(transcript.read_bytes()), messages=bot.messages)
    replays = sorted(root.glob("replay-*.jsonl"))
    return artifacts, ([json.loads(line) for line in replays[0].read_text().splitlines()] if replays else None), replays


def raising(exc):
    def fail(*args, **kwargs):
        raise exc
    return fail


# ---- 1. byte identity, on by default, opt-out

def test_capture_on_and_off_keep_prompts_replies_signed_logs_and_ledgers_byte_identical(tmp_path, monkeypatch):
    on, rows, _ = play(tmp_path / "on")
    monkeypatch.setenv(replay_capture.CAPTURE_ENV, "0")
    off, off_rows, off_files = play(tmp_path / "off")
    assert on == off and off_rows is None and not off_files
    assert len(on["requests"]) == 3 and on["ledgers"]["usage"] and b'"match_over": {"winner": 1' in on["replies"][-1][1]
    assert [r["kind"] for r in rows] == ["header", "frame", "frame", "frame"]
    header, last = rows[0], rows[-1]
    assert header["sources"] == [{"kind": "capture"}] and header["seats"] == {"1": "seat 1", "2": "cpu"}
    assert header["static"] == {"terrain": None, "elevation": None}  # a fixture world has no process memory
    assert [f["slice"] for f in rows[1:]] == [0, 1, 2] and last["tick"] == 30
    assert last["players"]["1"] == {"gold": 101, "population": 10, "popularity": 50, "housing": 12, "tax": 0,
                                   "rations": "normal", "idle_peasants": 3}
    assert sorted(last["units"]) == [[1, 1, "lord", 10, 10, 100], [2, 2, "lord", 90, 90, 70], [3, 1, "catapult", 12, 12, 50]]
    assert last["crew"] == {"3": [2, 4]} and sorted(b[0] for b in last["buildings"]) == [11, 12]
    assert last["match_over"] == {"status": "finished", "winner": 1, "reason": "lord dead"} and type(last["cost_us"]) is int


@pytest.mark.parametrize("value,on", [(None, True), ("1", True), ("0", False), ("false", False), (" OFF ", False), ("no", False)])
def test_opt_out_is_read_once_per_episode(tmp_path, monkeypatch, value, on):
    if value is not None:
        monkeypatch.setenv(replay_capture.CAPTURE_ENV, value)
    ref = MatchReferee(World(), {"ai_seat": 2}, 1, KEY, tmp_path)
    monkeypatch.setenv(replay_capture.CAPTURE_ENV, "1" if not on else "0")  # read at construction, not per slice
    assert (ref.capture is not None) is on
    ref.call(1, "end_turn", {})
    ref.log.close()
    assert len(list(tmp_path.glob("replay-*.jsonl"))) == int(on)


def test_container_passes_the_opt_out_through(monkeypatch):
    from env import container
    seen = []
    monkeypatch.setattr(container.subprocess, "run", lambda cmd, **kw: seen.append(cmd) or (_ for _ in ()).throw(OSError("stop")))
    monkeypatch.setenv(replay_capture.CAPTURE_ENV, "0")
    with pytest.raises(OSError):
        container.BridgeContainer().start()
    assert "STRONGHOLD_REPLAY_CAPTURE=0" in seen[0]


# ---- 2. fail open: each failure class leaves play, replies, the log and the ledgers unchanged

def fail_writes_after(capture, n):
    real, count = capture._write, [0]

    def write(line):
        count[0] += 1
        if count[0] > n:
            raise OSError(28, "No space left on device")
        real(line)
    capture._write = write


FAULTS = {
    "clock": lambda ref, mp: setattr(ref.capture, "clock", raising(OSError("clock"))),
    "read": lambda ref, mp: mp.setattr(replay_capture, "frame_from_states", raising(OSError("/proc/1/mem"))),
    "serialize": lambda ref, mp: mp.setattr(replay_capture, "frame_from_states",
                                            lambda states: {"players": {}, "units": [object()], "buildings": [], "crew": {}}),
    "nan": lambda ref, mp: mp.setattr(replay_capture, "frame_from_states",
                                      lambda states: {"players": {"1": {"gold": float("nan")}}, "units": [], "buildings": [], "crew": {}}),
    "open": lambda ref, mp: setattr(ref.capture, "path", ref.data_dir),  # a directory where the file belongs
    "write": lambda ref, mp: fail_writes_after(ref.capture, 2),  # header and frame 0, then a full disk
}


@pytest.mark.parametrize("kind", FAULTS)
def test_capture_faults_never_change_play(tmp_path, monkeypatch, kind):
    monkeypatch.setenv(replay_capture.CAPTURE_ENV, "0")
    off, _, _ = play(tmp_path / "off")
    monkeypatch.delenv(replay_capture.CAPTURE_ENV)
    refs = []
    out, rows, _ = play(tmp_path / kind, fault=lambda ref: (refs.append(ref), FAULTS[kind](ref, monkeypatch)))
    assert out == off
    if kind in ("clock", "read", "serialize", "nan"):  # drop each frame with a fixed reason; keep capturing
        reason = {"nan": "serialize"}.get(kind, kind)
        assert [r["kind"] for r in rows] == ["header", "dropped", "dropped", "dropped"]
        assert all(r == {"kind": "dropped", "slice": r["slice"], "reason": reason} for r in rows[1:])
    elif kind == "open":
        assert rows is None and refs[0].capture is None
    else:  # an I/O error stops capture for the match after what was written
        assert [r["kind"] for r in rows] == ["header", "frame"] and refs[0].capture is None


def test_a_failed_static_read_costs_only_the_backdrop(tmp_path, monkeypatch):
    monkeypatch.setattr(memory, "Terrain", raising(OSError("/proc/1/mem")))
    capture = replay_capture.ReplayCapture(tmp_path / "replay-x.jsonl", NS(pid=1, budget=None), {}, 1)
    capture.frame(0, {"tick": 1, "state": [{}, {}]}, None)
    capture.close()
    header, frame = [json.loads(line) for line in (tmp_path / "replay-x.jsonl").read_text().splitlines()]
    assert header["static"] == {"terrain": None, "elevation": None} and "no terrain layer" in header["gaps"]
    assert frame["kind"] == "frame" and "/proc" not in json.dumps(header)


# ---- 4/5. no private text: paths, hosts, keys, exception strings, outcome extras, order args, transcripts

def test_no_canary_reaches_the_replay(tmp_path):
    world = World(outcome={"winner": 1, "reason": "lord dead " + CANARY, "detail": CANARY,
                           "health": {"1": 5, "2": CANARY}, "full_health": None})
    _, rows, files = play(tmp_path / "home" / "someone", world=world)
    text = files[0].read_text()
    signed = next((tmp_path / "home" / "someone").glob("episode-*.jsonl")).read_text()
    transcript = (tmp_path / "home" / "someone" / "m.p1.messages.jsonl").read_text()
    assert CANARY in signed and CANARY in transcript  # it reached the referee, the signed log and the transcript ...
    for secret in (CANARY, "CANARY", "/proc", str(tmp_path), "someone", KEY.decode(), "reasoning", "note"):
        assert secret not in text  # ... but never the replay
    hostname = socket.gethostname()
    assert len(hostname) < 6 or hostname not in text
    assert rows[-1]["match_over"] == {"status": "finished", "winner": 1, "reason": "other", "health": {"1": 5}}
    assert not any("commands" in r or "events" in r for r in rows)


def test_a_failed_slice_writes_no_exception_text(tmp_path):
    _, rows, files = play(tmp_path / "m", world=World(fail_at=20))
    assert [r["kind"] for r in rows] == ["header", "frame", "frame"]  # the failed slice is never captured
    assert "CANARY" not in files[0].read_text() and rows[-1]["match_over"] is None
    signed = next((tmp_path / "m").glob("episode-*.jsonl")).read_text()
    assert CANARY in signed  # the referee still records its own error in the signed log
    assert replay_capture.public_outcome({"error": CANARY}) == {"status": "error"}


# ---- 4. size bounds

def test_frames_and_matches_are_bounded_with_markers(tmp_path, monkeypatch):
    path = tmp_path / "replay-x.jsonl"
    capture = replay_capture.ReplayCapture(path, NS(budget=None), {}, 1)
    big = {"tick": 1, "state": [{"units": [{"id": i, "type": "archer", "x": 1, "y": 1, "hp": 1} for i in range(200)]}, {}]}
    small = {"tick": 1, "state": [{}, {}]}
    monkeypatch.setattr(replay_capture, "MAX_FRAME_BYTES", 2000)
    capture.frame(0, big, None)
    capture.frame(1, small, None)
    monkeypatch.setattr(replay_capture, "MAX_MATCH_BYTES", path.stat().st_size + 400)
    for s in range(2, 10):
        capture.frame(s, small, None)
    rows = [json.loads(line) for line in path.read_text().splitlines()]
    assert rows[1] == {"kind": "dropped", "slice": 0, "reason": "frame_size"} and rows[2]["kind"] == "frame"
    assert rows[-1] == {"kind": "capture_end", "slice": rows[-1]["slice"], "reason": "match_size"}
    assert sum(r["kind"] == "capture_end" for r in rows) == 1 and path.stat().st_size <= replay_capture.MAX_MATCH_BYTES
    assert capture.closed


# ---- static ground layer and walls from the referee's fort scan

def test_static_layer_and_walls_reuse_referee_reads(tmp_path, monkeypatch):
    side = memory.MAP_SIDE
    logic = array.array("i", [memory.L_LAND] * memory.N_TILES)
    logic[0], logic[1], logic[2] = 0, memory.L_LAND | memory.L_TREES, memory.L_LAND | 0x1
    height = array.array("B", [0] * memory.N_TILES)
    height[1] = 0xF3
    terrain = NS(logic=logic, logic2=array.array("B", [0] * memory.N_TILES), height=height,
                 row_start=[y * 201 for y in range(side)], row_lo=[y * 201 for y in range(side)],
                 row_hi=[y * 201 + (201 if y else 3) for y in range(side)])  # 400 rows of 201 tiles; row 0 ends at x 3
    monkeypatch.setattr(memory, "Terrain", lambda pid: terrain)
    path = tmp_path / "replay-x.jsonl"
    capture = replay_capture.ReplayCapture(path, NS(pid=1, budget=None), {}, 1)
    snapshot = {"tick": 1, "state": [{}, {}]}
    forts = {1: {("wall", 5, 6): 7, ("building", 9, 1): 3}, 2: {("wall", 1, 2): 7}}
    capture.frame(0, snapshot, None, forts)
    capture.frame(1, snapshot, None, forts)
    capture.frame(2, snapshot, None, {**forts, 2: {}})
    capture.close()
    header, *frames = [json.loads(line) for line in path.read_text().splitlines()]
    static = header["static"]
    assert len(static["terrain"]) == len(static["elevation"]) == side
    assert static["terrain"][0][:4] == "~T^ " and static["terrain"][1][:2] == ".." and set(map(len, static["terrain"])) == {side}
    assert static["elevation"][0][:4] == "0f0 "
    assert frames[0]["walls"] == {"1": [[5, 6]], "2": [[1, 2]]} and "walls" not in frames[1]
    assert frames[2]["walls"] == {"1": [[5, 6]], "2": []}


# ---- 3. league: resume, collisions, export and retries

def test_a_stray_replay_never_blocks_resume_and_collisions_are_refused(tmp_path):
    rows = league.schedule(["a", "b"], [1])
    (tmp_path / (rows[0]["match_id"] + ".replay.jsonl")).write_text("torn {")
    assert league._pending_matches(rows, tmp_path / "results.jsonl") == rows
    with pytest.raises(ValueError, match="collides"):
        league._check_output_paths([{"match_id": "x"}, {"match_id": "x.replay"}])


def container_with(episode_rows, replay_text):
    class Container:
        log_key = KEY

        def __init__(self, **kwargs):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *args):
            pass

        def client(self, player):
            return NS(end_turn=lambda: {"results": [], "match_over": {"winner": 1, "reason": "lord dead"}}, close=lambda: None)

        def logs(self, directory):
            from pathlib import Path
            log = Log(Path(directory) / "bench" / "episode-abc.jsonl", KEY)
            for kind, data in episode_rows:
                log.write(kind, **data)
            log.close()
            if replay_text is not None:
                (Path(directory) / "bench" / "replay-abc.jsonl").write_text(replay_text)
    return Container


EPISODE = [("start", dict(scenario={}, seed=1, tick=0, scenario_name="s", scenario_sha256="s")),
           ("slice", dict(slice=0, tick=10, fingerprint="f", match_over={"winner": 1, "reason": "lord dead"})),
           ("match_end", dict(tick=10, outcome={"winner": 1, "reason": "lord dead"}))]


def test_run_match_exports_the_replay_and_a_retry_starts_it_over(tmp_path, monkeypatch):
    import env.container
    row = {"match_id": "m", "scenario": "s", "seed": 1, "p1": "nop", "p2": "nop"}
    log, target = tmp_path / "m.jsonl", tmp_path / "m.replay.jsonl"
    outside = tmp_path / "outside.txt"
    outside.write_text("keep")
    target.symlink_to(outside)  # an earlier attempt's link is replaced, never written through
    monkeypatch.setattr(env.container, "BridgeContainer", container_with(EPISODE, '{"kind":"header"}\n{"kind":"fr'))
    result, _ = league.run_match(row, log)  # a torn capture is never parsed as a canonical log candidate
    assert result["status"] == "finished" and league.verify(log, KEY)["valid"]
    assert target.read_text() == '{"kind":"header"}\n{"kind":"fr' and not target.is_symlink() and outside.read_text() == "keep"
    monkeypatch.setattr(env.container, "BridgeContainer", container_with(EPISODE, '{"kind":"header","n":2}\n'))
    league.run_match(row, log)
    assert target.read_text() == '{"kind":"header","n":2}\n'
    monkeypatch.setattr(env.container, "BridgeContainer", container_with(EPISODE, None))
    league.run_match(row, log)
    assert not target.exists()  # capture off or failed: no stale replay beside the new episode


def test_export_failure_never_changes_the_result(tmp_path, monkeypatch):
    import env.container
    import shutil
    row = {"match_id": "m", "scenario": "s", "seed": 1, "p1": "nop", "p2": "nop"}
    monkeypatch.setattr(env.container, "BridgeContainer", container_with(EPISODE, '{"kind":"header"}\n'))
    real = shutil.copyfile
    monkeypatch.setattr(shutil, "copyfile", lambda src, dst: (_ for _ in ()).throw(OSError(28, "full"))
                        if str(dst).endswith(".replay.jsonl") else real(src, dst))
    result, _ = league.run_match(row, tmp_path / "m.jsonl")
    assert result["status"] == "finished" and (tmp_path / "m.jsonl").exists() and not (tmp_path / "m.replay.jsonl").exists()


# ---- render: build merges the capture with the signed episode's orders; a raw capture renders alone

def test_build_merges_capture_world_with_episode_orders(tmp_path):
    root = tmp_path / "run"
    _, _, files = play(root)
    episode = next(root.glob("episode-*.jsonl"))
    src = tmp_path / "src"
    src.mkdir()
    (src / "m.jsonl").write_bytes(episode.read_bytes())
    (src / "m.replay.jsonl").write_bytes(files[0].read_bytes())
    rv.build([src], tmp_path / "out", key=KEY)
    rows = [json.loads(line) for line in (tmp_path / "out" / "m.replay.jsonl").read_text().splitlines()]
    assert {s["kind"] for s in rows[0]["sources"]} == {"episode", "capture"} and rows[0]["types"]["lord"]["max_hp"] == 100
    assert rows[1]["commands"] and rows[1]["units"] and rows[-1]["crew"] == {"3": [2, 4]}
    assert (tmp_path / "out" / "m.html").exists()
    data = rv.render_match(files[0], tmp_path / "raw.html")
    assert data["header"]["types"]["catapult"]["class"] == "siege" and len(data["frames"]) == 3


def test_build_reprojects_an_unsigned_capture_and_survives_a_torn_one(tmp_path):
    root = tmp_path / "run"
    _, rows, files = play(root)
    episode = next(root.glob("episode-*.jsonl")).read_bytes()
    canary = "canary_7c1e"
    rows[0]["static"] = {"terrain": ["~" * 399 + "X"] * 400, "elevation": [CANARY] * 400, "extra": CANARY}
    rows[1]["units"].append([9, 1, CANARY, 1, 1, 1])
    rows[1]["units"].append([10, 1, "archer", 1, 1, 1, CANARY])
    rows[1].update(note=CANARY, crew={"3": [2, 4], CANARY: [1, 1], "4": [CANARY, 1]}, walls={"1": [[1, 2], [CANARY, 3]], CANARY: []})
    rows[1]["players"]["1"].update(note=CANARY, rations=CANARY)
    rows[1]["players"][CANARY] = {"gold": 1}
    rows[2]["units"][0][2] = canary  # a type-shaped string passes, as any unit name would
    src = tmp_path / "src"
    src.mkdir()
    (src / "m.jsonl").write_bytes(episode)
    (src / "m.replay.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows))
    (src / "t.jsonl").write_bytes(episode)
    (src / "t.replay.jsonl").write_bytes(files[0].read_bytes()[:-20])  # torn mid-row
    _, rejected = rv.build([src], tmp_path / "out", key=KEY)
    assert rejected == []
    merged = (tmp_path / "out" / "m.replay.jsonl").read_text()
    assert "CANARY" not in merged and "worker-host" not in merged and "/proc" not in merged
    out = [json.loads(line) for line in merged.splitlines()]
    assert out[0]["static"] == {"terrain": None} and out[1]["crew"] == {"3": [2, 4]} and out[1]["walls"] == {"1": [[1, 2]]}
    assert len(out[1]["units"]) == 3 and out[1]["players"]["1"]["gold"] == 101 and "rations" not in out[1]["players"]["1"]
    torn = [json.loads(line) for line in (tmp_path / "out" / "t.replay.jsonl").read_text().splitlines()]
    assert [s["kind"] for s in torn[0]["sources"]] == ["episode"] and torn[1]["commands"]  # falls back to the episode
