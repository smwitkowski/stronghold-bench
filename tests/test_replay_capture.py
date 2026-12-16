"""Live replay capture is on by default, inert and fail-open. Fixture worlds, fake model; no game, Docker or network."""
import array
import datetime
import json
import os
import pathlib
import queue
import shutil
import socket
import subprocess
import threading
import time
from types import SimpleNamespace as NS

import pytest
from starlette.testclient import TestClient

from bridge import memory, replay_capture
from bridge.referee import Log, MatchReferee
from bridge.server import create_app
from env import opponents
from eval import league
from eval import replay_viewer as rv
from eval.verify import verify

KEY = b"key-canary-5f1d"
CANARY = "CANARY-7c1e /proc/4242/mem worker-host.internal"
SCENARIO = {"ai_seat": 2, "slice_ticks": 10, "alert_min_ticks": 5, "scenario_name": "fixture"}


@pytest.fixture(autouse=True)
def _env(monkeypatch):
    """Tests pick capture explicitly; an operator's opt-out must not leak in. Client spans are #30's, not ours."""
    monkeypatch.delenv(replay_capture.CAPTURE_ENV, raising=False)
    monkeypatch.setenv(opponents.TIMING_CAPTURE_ENV, "0")
    monkeypatch.setattr(league, "REPLAY_WAIT", 0.5)  # exports with no capture to wait for stay quick


class World:
    """A paused two-seat game that records every action and state read with its tick; the match ends at tick 30."""

    def __init__(self, outcome=None, fail_at=None, defer=0, gold=100):
        self.tick, self.budget, self.events, self.actions, self.gold = 0, 600, [], [], gold
        self.outcome = outcome or {"winner": 1, "reason": "lord dead"}
        self.fail_at, self.defer = fail_at, defer

    def state(self, player):
        self.actions.append(("state", player, self.tick))
        units = [{"id": 1, "type": "lord", "owner": 1, "x": 10, "y": 10, "hp": 100},
                 {"id": 2, "type": "lord", "owner": 2, "x": 90, "y": 90, "hp": 100 - self.tick},
                 {"id": 3, "type": "catapult", "owner": 1, "x": 12, "y": 12, "hp": 50,
                  **({"crew": 2, "max_crew": 4} if player == 1 else {})}]
        return {"tick": self.tick, "gold": self.gold + player, "popularity": 50, "population": 10, "housing": 12, "tax": 0,
                "rations": "normal", "idle_peasants": 3, "stock": {"gold": 100}, "units": units,
                "buildings": [{"id": 10 + player, "type": "keep", "x": 10, "y": 10, "hp": 0, "max_hp": 0}]}

    def match_result(self):
        return dict(self.outcome) if self.tick >= 30 else None

    def flush_deferred_effects(self):
        self.actions.append(("flush", self.tick))
        if self.fail_at is not None and self.tick >= self.fail_at:
            raise OSError(CANARY)

    def advance_observed(self, ticks, observe):
        for _ in range(ticks):
            self.tick += 1
            if observe():
                break

    def build(self, building, x, y, player):
        self.actions.append(("build", building, self.tick + self.defer))
        return {}

    def look(self, x, y, player):
        return {"x": x, "y": y}


def freeze(monkeypatch, ts):
    """Every wall-clock source the seat and ledgers read: datetime.now (ledger ts) and time.monotonic (elapsed_ms)."""
    class Frozen(datetime.datetime):
        @classmethod
        def now(cls, tz=None):
            return datetime.datetime.fromisoformat(ts)
    monkeypatch.setattr(datetime, "datetime", Frozen)
    monkeypatch.setattr(time, "monotonic", lambda: 1000.0)


def play(root, monkeypatch, *, fault=None, world=None, ts="2026-12-13T00:00:00+00:00"):
    """An LLM seat 1 against the AI seat through the HTTP referee with a real meter, until the match ends. Returns raw
    bytes of every artifact capture must not change, the world's ordered actions and state reads, and the replay."""
    root.mkdir(parents=True)
    freeze(monkeypatch, ts)
    world = world or World()
    ref = MatchReferee(world, SCENARIO, 1, KEY, root)
    ref.player = lambda request: {"a": 1}.get(request.headers.get("seat"))
    if fault:
        fault(ref)
    meter = league.BudgetMeter(root / "spend.jsonl", budget=10, prices={"m": [1, 1]})
    requests, replies = [], []

    def create(**kwargs):
        requests.append(json.dumps(kwargs, default=str))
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
        ref.capture.close(timeout=5)
    artifacts = dict(requests=requests, replies=replies, signed=ref.log.path.read_bytes(),
                     ledgers={k: (root / f"{k}.jsonl").read_bytes() for k in ("spend", "usage")},
                     transcript=transcript.read_bytes(), messages=bot.messages, actions=list(world.actions))
    replays = sorted(root.glob("replay-*.jsonl"))
    return artifacts, ([json.loads(line) for line in replays[0].read_text().splitlines()] if replays else None), replays


def changed(a, b):
    return sorted(k for k in a if a[k] != b[k])


def raising(exc):
    def fail(*args, **kwargs):
        raise exc
    return fail


def replay_files(monkeypatch, write):
    """Route every write to a replay-* file through write(line, real_write): the writer's only I/O path."""
    real_open = pathlib.Path.open

    def open_(self, *args, **kwargs):
        stream = real_open(self, *args, **kwargs)
        if not self.name.startswith("replay-") or (args[:1] or [kwargs.get("mode", "r")])[0] != "x":
            return stream
        return NS(write=lambda line: write(line, stream.write), flush=stream.flush, close=stream.close)
    monkeypatch.setattr(pathlib.Path, "open", open_)


# ---- 1. identity: raw bytes, ordered actions, state reads; on by default, opt-out

def test_capture_on_and_off_keep_every_artifact_byte_identical(tmp_path, monkeypatch):
    on, rows, _ = play(tmp_path / "on", monkeypatch)
    monkeypatch.setenv(replay_capture.CAPTURE_ENV, "0")
    off, off_rows, off_files = play(tmp_path / "off", monkeypatch)
    assert changed(on, off) == [] and off_rows is None and not off_files
    assert [a[2] for a in on["actions"] if a[0] == "build"] == [0, 10, 20]  # the canary-argument build is refused at parse
    assert sum(a[0] == "state" for a in on["actions"]) == 3 * 2 + 3 * 1  # two per slice snapshot, one per seat read
    assert b'"ts": "2026-12-13T00:00:00+00:00"' in on["ledgers"]["spend"] and on["ledgers"]["usage"]
    assert [r["kind"] for r in rows] == ["header", "frame", "frame", "frame"]
    header, last = rows[0], rows[-1]
    assert header["sources"] == [{"kind": "capture"}] and header["ai_seat"] == 2
    assert header.keys() == replay_capture.HEADER_KEYS  # the export's exact-schema check depends on it
    assert header["static"] == {"terrain": None, "elevation": None}  # a fixture world has no process memory
    signed = [json.loads(line) for line in on["signed"].splitlines()]
    assert [r["fingerprint"] for r in rows[1:]] == [r["fingerprint"] for r in signed if r["kind"] == "slice"]
    assert [f["slice"] for f in rows[1:]] == [0, 1, 2] and last["tick"] == 30
    assert last["players"]["1"] == {"gold": 101, "population": 10, "popularity": 50, "housing": 12, "tax": 0,
                                   "rations": "normal", "idle_peasants": 3}
    assert sorted(last["units"]) == [[1, 1, "lord", 10, 10, 100], [2, 2, "lord", 90, 90, 70], [3, 1, "catapult", 12, 12, 50]]
    assert last["crew"] == {"3": [2, 4]} and sorted(b[0] for b in last["buildings"]) == [11, 12]
    assert last["match_over"] == {"status": "finished", "winner": 1, "reason": "lord dead"} and type(last["cost_us"]) is int


@pytest.mark.parametrize("mutation,field", [
    (dict(world=World(defer=1)), "actions"),  # an action applied one tick later
    (dict(fault=lambda ref: setattr(ref.capture, "frame", (lambda real: lambda *a: (ref.game.state(player=1), real(*a)))(
        ref.capture.frame))), "actions"),  # one extra state read per slice
    (dict(ts="2026-12-13T00:00:01+00:00"), "ledgers"),  # a ledger timestamp
])
def test_the_identity_check_catches_each_mutation(tmp_path, monkeypatch, mutation, field):
    base, _, _ = play(tmp_path / "base", monkeypatch)
    mutated, _, _ = play(tmp_path / "mutated", monkeypatch, **mutation)
    assert field in changed(base, mutated)


@pytest.mark.parametrize("value,on", [(None, True), ("1", True), ("0", False), ("false", False), (" OFF ", False), ("no", False)])
def test_opt_out_is_read_once_per_episode(tmp_path, monkeypatch, value, on):
    if value is not None:
        monkeypatch.setenv(replay_capture.CAPTURE_ENV, value)
    ref = MatchReferee(World(), {"ai_seat": 2}, 1, KEY, tmp_path)
    monkeypatch.setenv(replay_capture.CAPTURE_ENV, "1" if not on else "0")  # read at construction, not per slice
    assert (ref.capture is not None) is on
    ref.call(1, "end_turn", {})
    ref.log.close()
    if ref.capture:
        ref.capture.close(timeout=5)
    assert len(list(tmp_path.glob("replay-*.jsonl"))) == int(on)


def test_container_passes_the_opt_out_through(monkeypatch):
    from env import container
    seen = []
    monkeypatch.setattr(container.subprocess, "run", lambda cmd, **kw: seen.append(cmd) or (_ for _ in ()).throw(OSError("stop")))
    monkeypatch.setenv(replay_capture.CAPTURE_ENV, "0")
    with pytest.raises(OSError):
        container.BridgeContainer().start()
    assert "STRONGHOLD_REPLAY_CAPTURE=0" in seen[0]


# ---- 2. fail open: each failure class leaves every artifact unchanged

def _full_disk(monkeypatch):
    monkeypatch.setattr(replay_capture.os, "statvfs", lambda path: NS(f_bavail=replay_capture.FREE_RESERVE_BYTES + 100, f_frsize=1))


FAULTS = {
    "setup": lambda ref, mp: None,  # installed before the referee exists, below
    "clock": lambda ref, mp: setattr(ref.capture, "clock", raising(OSError("clock"))),
    "read": lambda ref, mp: mp.setattr(replay_capture, "frame_from_states", raising(OSError("/proc/1/mem"))),
    "serialize": lambda ref, mp: mp.setattr(replay_capture, "frame_from_states",
                                            lambda states: {"players": {}, "units": [object()], "buildings": [], "crew": {}}),
    "nan": lambda ref, mp: mp.setattr(replay_capture, "frame_from_states",
                                      lambda states: {"players": {"1": {"gold": float("nan")}}, "units": [], "buildings": [], "crew": {}}),
    "open": lambda ref, mp: setattr(ref.capture, "path", ref.data_dir),  # a directory where the file belongs
    "write": lambda ref, mp: replay_files(mp, lambda line, real: (_ for _ in ()).throw(OSError(28, "No space left on device"))
                                          if '"slice":1' in line else real(line)),
    "disk_reserve": lambda ref, mp: _full_disk(mp),
}


@pytest.mark.parametrize("kind", FAULTS)
def test_capture_faults_never_change_play(tmp_path, monkeypatch, kind):
    monkeypatch.setenv(replay_capture.CAPTURE_ENV, "0")
    off, _, _ = play(tmp_path / "off", monkeypatch)
    monkeypatch.delenv(replay_capture.CAPTURE_ENV)
    if kind == "setup":
        monkeypatch.setattr(replay_capture, "ReplayCapture", raising(RuntimeError("can't start new thread")))
    refs = []
    out, rows, _ = play(tmp_path / kind, monkeypatch, fault=lambda ref: (refs.append(ref), FAULTS[kind](ref, monkeypatch)))
    assert changed(out, off) == []
    if kind in ("clock", "read", "serialize", "nan"):  # drop each frame with a fixed reason; keep capturing
        reason = {"nan": "serialize"}.get(kind, kind)
        assert [r["kind"] for r in rows] == ["header", "dropped", "dropped", "dropped"]
        assert all(r == {"kind": "dropped", "slice": r["slice"], "reason": reason} for r in rows[1:])
    elif kind == "write":  # an I/O error stops capture after what was written
        assert [r["kind"] for r in rows] == ["header", "frame"] and refs[0].capture.stopped
    else:  # setup, open and a disk below the reserve: no replay at all
        assert rows is None


@pytest.mark.parametrize("boundary", ["frame", "finish"])
def test_an_unexpected_fault_at_a_capture_boundary_never_reaches_the_match(tmp_path, monkeypatch, boundary):
    """frame() and finish() catch their own faults; the referee's outer guard catches anything else they raise."""
    monkeypatch.setenv(replay_capture.CAPTURE_ENV, "0")
    off, _, _ = play(tmp_path / "off", monkeypatch)
    monkeypatch.delenv(replay_capture.CAPTURE_ENV)
    monkeypatch.setattr(replay_capture.ReplayCapture, boundary, raising(RuntimeError(CANARY)))
    captures = []
    on, _, _ = play(tmp_path / boundary, monkeypatch, fault=lambda ref: captures.append(ref.capture))
    assert changed(on, off) == []  # same signed bytes as capture off: no referee error, no error outcome
    captures[0].thread.join(2)
    assert not captures[0].thread.is_alive()  # the detached writer was retired, not left idling
    assert json.loads(on["signed"].splitlines()[-1])["outcome"] == {"winner": 1, "reason": "lord dead"}


def test_a_failed_static_read_costs_only_the_backdrop(tmp_path, monkeypatch):
    monkeypatch.setattr(memory, "Terrain", raising(OSError("/proc/1/mem")))
    capture = replay_capture.ReplayCapture(tmp_path / "replay-x.jsonl", 1, {}, 1, None)
    capture.frame(0, {"tick": 1, "state": [{}, {}]}, None)
    capture.close(timeout=5)
    header, frame = [json.loads(line) for line in (tmp_path / "replay-x.jsonl").read_text().splitlines()]
    assert header["static"] == {"terrain": None, "elevation": None} and frame["kind"] == "frame"
    assert "/proc" not in json.dumps(header)


# ---- 4/5. no private text in the capture: paths, hosts, keys, exception strings, outcome extras, order args, transcripts

def test_no_canary_reaches_the_replay(tmp_path, monkeypatch):
    world = World(outcome={"winner": 1, "reason": "lord dead " + CANARY, "detail": CANARY,
                           "health": {"1": 5, "2": CANARY}, "full_health": None})
    root = tmp_path / "home" / "someone"
    _, rows, files = play(root, monkeypatch, world=world)
    text = files[0].read_text()
    assert CANARY in next(root.glob("episode-*.jsonl")).read_text() and CANARY in (root / "m.p1.messages.jsonl").read_text()
    for secret in ("CANARY", "/proc", str(tmp_path), "someone", KEY.decode(), "reasoning", "note"):
        assert secret not in text
    hostname = socket.gethostname()
    assert len(hostname) < 6 or hostname not in text
    assert rows[-1]["match_over"] == {"status": "finished", "winner": 1, "reason": "other", "health": {"1": 5}}
    assert not any("commands" in r or "events" in r for r in rows)


def test_a_failed_slice_writes_no_exception_text(tmp_path, monkeypatch):
    _, rows, files = play(tmp_path / "m", monkeypatch, world=World(fail_at=20))
    assert [r["kind"] for r in rows] == ["header", "frame", "frame"]  # the failed slice is never captured
    assert "CANARY" not in files[0].read_text() and rows[-1]["match_over"] is None
    assert CANARY in next((tmp_path / "m").glob("episode-*.jsonl")).read_text()
    assert replay_capture.public_outcome({"error": CANARY}) == {"status": "error"}


# ---- 4. size bounds and a stalled writer

def _full_ground(monkeypatch):
    """A full-size ground layer: 400 rows of 400 chars in both layers, as a real map gives."""
    side = replay_capture.MAP_SIZE
    monkeypatch.setattr(replay_capture, "static_layer", lambda pid: {"terrain": ["." * side] * side, "elevation": ["0" * side] * side})


def _rows(path):
    return [json.loads(line) for line in path.read_text().splitlines()]


def test_the_byte_cap_counts_the_header_and_a_frame_cap_drops_one_frame(tmp_path, monkeypatch):
    _full_ground(monkeypatch)
    path = tmp_path / "replay-x.jsonl"
    probe = replay_capture.ReplayCapture(tmp_path / "replay-probe.jsonl", 1, {}, 1, None)
    probe.frame(0, {"tick": 1, "state": [{}, {}]}, None)
    probe.close(timeout=5)
    header = len((tmp_path / "replay-probe.jsonl").read_text().splitlines()[0]) + 1
    frame = {"tick": 1, "state": [{"units": [{"id": i, "type": "archer", "x": 1, "y": 1, "hp": 1} for i in range(20)]}, {}]}
    monkeypatch.setattr(replay_capture, "MAX_MATCH_BYTES", header + 3000)  # room for the header and a few frames only
    monkeypatch.setattr(replay_capture, "MAX_FRAME_BYTES", 2000)
    capture = replay_capture.ReplayCapture(path, 1, {}, 1, None)
    capture.frame(0, {"tick": 1, "state": [{"units": [{"id": i, "type": "archer", "x": 1, "y": 1, "hp": 1} for i in range(200)]}, {}]}, None)
    for s in range(1, 8):
        capture.frame(s, frame, None)
        time.sleep(0.01)  # keep the queue from filling: this test is about bytes, not drops
    capture.close(timeout=5)
    rows = _rows(path)
    assert path.stat().st_size <= replay_capture.MAX_MATCH_BYTES  # on disk, header included
    assert rows[0]["kind"] == "header" and len(rows[0]["static"]["terrain"]) == replay_capture.MAP_SIZE
    assert rows[1] == {"kind": "dropped", "slice": 0, "reason": "frame_size"} and rows[2]["kind"] == "frame"
    assert rows[-1] == {"kind": "capture_end", "reason": "match_size"} and sum(r["kind"] == "capture_end" for r in rows) == 1


def test_a_stalled_writer_drops_frames_and_never_blocks(tmp_path, monkeypatch):
    gate = threading.Event()
    replay_files(monkeypatch, lambda line, real: (gate.wait(10), real(line))[1])
    monkeypatch.setattr(replay_capture, "QUEUE_FRAMES", 1)
    capture = replay_capture.ReplayCapture(tmp_path / "replay-x.jsonl", None, {}, 1, None)
    started = time.perf_counter()
    for s in range(6):
        capture.frame(s, {"tick": s, "state": [{}, {}]}, None)
        time.sleep(0.02)  # let the writer take the first line and stall on it
    capture.finish()
    assert time.perf_counter() - started < 2  # six frames and finish() never waited for the stalled write
    gate.set()
    capture.thread.join(5)
    rows = _rows(tmp_path / "replay-x.jsonl")
    kept = [r["slice"] for r in rows if r["kind"] == "frame"]
    assert kept[0] == 0 and len(kept) < 6 and not capture.thread.is_alive()
    assert sorted(r["slice"] for r in rows[1:]) == list(range(6))  # every refused slice has a marker


def test_drops_behind_a_blocked_writer_are_marked_without_a_later_frame(tmp_path, monkeypatch):
    """13 frames against a blocked writer and an 8-frame queue: the last slices have no later frame to carry their
    markers, and the match never calls finish() (an unfinished match). The writer marks them once it is free."""
    gate = threading.Event()
    replay_files(monkeypatch, lambda line, real: (gate.wait(10), real(line))[1])
    path = tmp_path / "replay-x.jsonl"
    capture = replay_capture.ReplayCapture(path, None, {}, 1, None)
    for s in range(13):
        capture.frame(s, {"tick": s, "state": [{}, {}]}, None)
        time.sleep(0.01)
    assert list(capture.lost)  # some slices were refused while the writer was blocked
    gate.set()
    deadline = time.perf_counter() + 5
    while time.perf_counter() < deadline and len(_rows(path)) < 14:
        time.sleep(0.05)
    rows = _rows(path)
    dropped = [r["slice"] for r in rows if r["kind"] == "dropped"]
    assert dropped and all(r == {"kind": "dropped", "slice": r["slice"], "reason": "queue_full"} for r in rows if r["kind"] == "dropped")
    assert sorted(r["slice"] for r in rows[1:]) == list(range(13))
    capture.close(timeout=5)


def test_the_writer_drains_a_final_frame_queued_after_its_timeout(tmp_path, monkeypatch):
    """Forced interleaving: the writer's get() times out, then slice 1 and finish() arrive before it looks at closed."""
    timed_out, resume = threading.Event(), threading.Event()

    class Paused(queue.Queue):
        first = True

        def get(self, *args, **kwargs):
            if Paused.first:
                Paused.first = False
                timed_out.set()
                resume.wait(5)
                raise queue.Empty
            return super().get(*args, **kwargs)
    monkeypatch.setattr(replay_capture, "queue", NS(Queue=Paused, Empty=queue.Empty, Full=queue.Full))
    path = tmp_path / "replay-x.jsonl"
    capture = replay_capture.ReplayCapture(path, None, {}, 1, None)
    assert timed_out.wait(5)
    capture.frame(0, {"tick": 1, "state": [{}, {}]}, None)
    capture.frame(1, {"tick": 2, "state": [{}, {}]}, None)
    capture.finish()
    resume.set()
    capture.thread.join(5)
    assert [r["slice"] for r in _rows(path) if r["kind"] == "frame"] == [0, 1]


def test_the_writer_exits_only_on_closure_seen_before_an_empty_queue(tmp_path, monkeypatch):
    """Forced interleaving: the writer reads closed as False after a timeout, then slice 1 and finish() land before it
    decides to exit. It must go round again and write slice 1."""
    timed_out, resume = threading.Event(), threading.Event()

    class Paused(queue.Queue):
        first = True

        def get(self, *args, **kwargs):
            if Paused.first:
                Paused.first = False
                timed_out.set()
                resume.wait(5)
                raise queue.Empty
            return super().get(*args, **kwargs)

    class Flipping(replay_capture.ReplayCapture):
        flip = 0

        @property
        def closed(self):
            if self.flip == 1:  # the writer's first look after the forced timeout
                self.flip = 2
                self.frame(1, {"tick": 2, "state": [{}, {}]}, None)
                self._closed = True
                self.queue.put_nowait(None)
                return False
            return self._closed

        @closed.setter
        def closed(self, value):
            self._closed = value

    monkeypatch.setattr(replay_capture, "queue", NS(Queue=Paused, Empty=queue.Empty, Full=queue.Full))
    path = tmp_path / "replay-x.jsonl"
    capture = Flipping(path, None, {}, 1, None)
    assert timed_out.wait(5)
    capture.frame(0, {"tick": 1, "state": [{}, {}]}, None)
    capture.flip = 1
    resume.set()
    capture.thread.join(5)
    assert [r["slice"] for r in _rows(path) if r["kind"] == "frame"] == [0, 1]


def test_a_warm_reload_never_puts_the_next_games_ground_in_a_header(tmp_path, monkeypatch):
    reading, release = threading.Event(), threading.Event()

    def slow_ground(pid):  # the read is still running when the reset reloads the game
        reading.set()
        release.wait(5)
        return {"terrain": ["." * 400] * 400, "elevation": None}
    monkeypatch.setattr(replay_capture, "static_layer", slow_ground)
    seen = []
    ref = MatchReferee(World(), SCENARIO, 1, KEY, tmp_path, game_factory=lambda old, scenario, seed: (
        seen.append(getattr(previous, "retired", False)), release.set(), World())[2])
    previous = ref.capture
    ref.call(1, "end_turn", {})
    assert reading.wait(5)
    ref.reset()
    assert seen == [True]  # retired before the reload started
    previous.thread.join(5)
    ref.log.close()
    ref.capture.close(timeout=5)
    assert _rows(previous.path)[0]["static"] == {"terrain": None, "elevation": None}  # never the next game's ground


# ---- 2/4. run_match with the real referee: storage failures and a slow writer never change the result

def league_match(root, monkeypatch, *, capture=True, max_seconds=None, costs=(0.0,), replays=None, world=None, out=None):
    """run_match against an in-process referee (a fresh container: its own data and replay dirs). Each turn advances a
    controlled clock by the next cost. out: the host output directory, shared across calls for a retry."""
    out_dir = out or root / "out"
    for d in (root / "data", root / "replay", out_dir):
        d.mkdir(parents=True, exist_ok=True)
    if capture:
        monkeypatch.delenv(replay_capture.CAPTURE_ENV, raising=False)
    else:
        monkeypatch.setenv(replay_capture.CAPTURE_ENV, "0")
    ref = MatchReferee(world or World(), SCENARIO, 1, KEY, root / "data", replay_dir=root / "replay")
    clock, spend = [0.0], iter(list(costs) + [0.001] * 10)
    monkeypatch.setattr(league.time, "monotonic", lambda: clock[0])

    class Client:
        def end_turn(self):
            clock[0] += next(spend)
            return ref.call(1, "end_turn", {})

        def close(self):
            pass

    class Container:
        log_key = KEY

        def __init__(self, **kwargs):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *args):
            pass

        def client(self, player):
            return Client()

        def logs(self, directory):
            (pathlib.Path(directory) / "bench").mkdir()
            for f in (root / "data").glob("*.jsonl"):  # docker cp of DATA_DIR: everything in it, as the container would
                shutil.copyfile(f, pathlib.Path(directory) / "bench" / f.name)

        def replays(self, directory, timeout=None):  # docker cp of REPLAY_DIR as it is now; never waits for the writer
            if replays:
                replays()
            shutil.copytree(root / "replay", pathlib.Path(directory) / "bench-replay")
    import env.container
    monkeypatch.setattr(env.container, "BridgeContainer", Container)
    row = {"match_id": "m", "scenario": "s", "seed": 1, "p1": "nop", "p2": "cpu"}
    result = {}

    def run():
        try:
            result["value"] = league.run_match(row, out_dir / "m.jsonl", max_seconds=max_seconds)[0]
        except Exception as exc:
            result["error"] = exc
    worker = threading.Thread(target=run, daemon=True)
    worker.start()
    worker.join(10)
    assert not worker.is_alive(), "run_match blocked on replay capture"
    ref.log.close()
    if "error" in result:
        raise result["error"]
    return result["value"], (out_dir / "m.jsonl").read_bytes(), out_dir / "m.replay.jsonl"


def test_a_slow_writer_never_changes_which_turns_run(tmp_path, monkeypatch):
    """Turn one takes 990 ms of a one-second limit: capture off finishes in three slices, so capture on must too."""
    off, off_episode, _ = league_match(tmp_path / "off", monkeypatch, capture=False, max_seconds=1.0, costs=(0.99,))
    assert off["status"] == "finished" and off["outcome"]["winner"] == 1
    gate = threading.Event()
    replay_files(monkeypatch, lambda line, real: (gate.wait(30), real(line))[1])  # every replay write stalls
    monkeypatch.setattr(league, "REPLAY_WAIT", 0.5)
    try:
        on, on_episode, _ = league_match(tmp_path / "slow", monkeypatch, max_seconds=1.0, costs=(0.99,))
    finally:
        gate.set()
    assert on == off and on_episode == off_episode
    replay_files(monkeypatch, lambda line, real: (_ for _ in ()).throw(OSError(28, "No space left on device")))
    failing, failing_episode, target = league_match(tmp_path / "failing", monkeypatch, max_seconds=1.0, costs=(0.99,))
    assert failing == off and failing_episode == off_episode and not target.exists()


@pytest.mark.parametrize("point", ["setup", "frame_write", "disk_reserve", "staging", "replay_copy"])
def test_storage_failures_leave_the_signed_episode_and_result_unchanged(tmp_path, monkeypatch, point):
    off, off_episode, _ = league_match(tmp_path / "off", monkeypatch, capture=False)
    hook = None
    if point == "setup":
        monkeypatch.setattr(replay_capture, "ReplayCapture", raising(RuntimeError("can't start new thread")))
    elif point == "frame_write":
        replay_files(monkeypatch, lambda line, real: (_ for _ in ()).throw(OSError(28, "No space left on device")))
    elif point == "disk_reserve":
        _full_disk(monkeypatch)
    elif point == "staging":
        hook = raising(OSError(28, "No space left on device"))
    else:
        real = shutil.copyfile
        monkeypatch.setattr(shutil, "copyfile", lambda src, dst, **kw: (_ for _ in ()).throw(OSError(28, "quota"))
                            if pathlib.Path(dst).name.startswith(".replay-") else real(src, dst, **kw))
    on, on_episode, target = league_match(tmp_path / point, monkeypatch, replays=hook)
    assert on == off and on_episode == off_episode and verify(tmp_path / point / "out" / "m.jsonl", KEY)["valid"]
    assert not target.exists() and not list((tmp_path / point / "out").glob(".replay-*"))


def test_the_signed_episode_is_saved_before_the_replay(tmp_path, monkeypatch):
    # the signed episode is published by league._publish (temporary file + rename), the replay by shutil.copyfile
    order, real, publish = [], shutil.copyfile, league._publish
    monkeypatch.setattr(shutil, "copyfile", lambda src, dst, **kw: (order.append(pathlib.Path(dst).name), real(src, dst, **kw))[1])
    monkeypatch.setattr(league, "_publish", lambda src, dst: (order.append(pathlib.Path(dst).name), publish(src, dst))[1])
    result, _, target = league_match(tmp_path / "m", monkeypatch)
    assert result["status"] == "finished" and target.exists()
    assert order.index("m.jsonl") < min(i for i, name in enumerate(order) if name.startswith(".replay-"))
    monkeypatch.setattr(league, "_publish", lambda src, dst: (_ for _ in ()).throw(OSError(28, "quota"))
                        if pathlib.Path(dst).name == "m.jsonl" else publish(src, dst))
    with pytest.raises(OSError):
        league_match(tmp_path / "full", monkeypatch)
    assert not (tmp_path / "full" / "out" / "m.replay.jsonl").exists()  # no replay without its signed episode


# ---- 3. league: IDs, recorded owners, files on disk, retries

def signed_episode(path):
    log = Log(path, KEY)
    outcome = {"winner": 1, "reason": "lord dead"}
    log.write("start", scenario={}, seed=1, tick=0, scenario_name="s", scenario_sha256="s")
    log.write("slice", slice=0, tick=10, fingerprint="f", match_over=outcome)
    log.write("match_end", tick=10, outcome=outcome)
    log.close()


def test_a_later_schedule_never_erases_another_matchs_signed_episode(tmp_path, monkeypatch):
    rows = [{"match_id": "m.replay", "unit_id": "u", "p1": "nop", "p2": "cpu", "seed": 1, "scenario": "s"}]
    never = raising(AssertionError("a refused schedule ran a match"))  # hermetic: a regression never reaches Docker
    with pytest.raises(ValueError, match="must not end in .replay"):  # first invocation: refused before anything runs
        league.run_league(rows, tmp_path, never)
    with pytest.raises(ValueError, match="must not end in .replay"):
        league._check_output_paths([{"match_id": "X.RePlay"}])
    # A directory from before the rule: a recorded m.replay whose signed episode is m's replay name.
    signed_episode(tmp_path / "m.replay.jsonl")
    (tmp_path / "results.jsonl").write_text(json.dumps({"match_id": "m.replay", "status": "finished", "winner": 1}) + "\n")
    kept = (tmp_path / "m.replay.jsonl").read_bytes()
    second = [{**rows[0], "match_id": "m"}]
    with pytest.raises(RuntimeError, match="replay path holds another match"):  # second invocation: refused
        league.run_league(second, tmp_path, never)
    (tmp_path / "results.jsonl").unlink()  # an unrecorded (orphaned) signed file is protected by its content
    with pytest.raises(RuntimeError, match="replay path holds another match"):
        league.run_league(second, tmp_path, never)
    league_match(tmp_path / "direct", monkeypatch)  # and run_match itself never replaces a non-replay file
    (tmp_path / "direct" / "out" / "m.replay.jsonl").unlink()
    signed_episode(tmp_path / "direct" / "out" / "m.replay.jsonl")
    before = (tmp_path / "direct" / "out" / "m.replay.jsonl").read_bytes()
    assert league._signed_looking(tmp_path / "direct" / "out" / "m.replay.jsonl") and not league._is_replay(
        tmp_path / "direct" / "out" / "m.replay.jsonl")
    league._export_replay(NS(replays=raising(AssertionError("never staged"))), "episode-x.jsonl", tmp_path / "direct" / "out" / "m.jsonl")
    assert (tmp_path / "direct" / "out" / "m.replay.jsonl").read_bytes() == before
    assert (tmp_path / "m.replay.jsonl").read_bytes() == kept and verify(tmp_path / "m.replay.jsonl", KEY)["valid"]


def test_a_stray_replay_never_blocks_resume_and_a_retry_replaces_it(tmp_path, monkeypatch):
    rows = league.schedule(["a", "b"], [1])
    (tmp_path / (rows[0]["match_id"] + ".replay.jsonl")).write_text('{"kind":"header","format":1}\n{"kind":"fr')
    assert league._pending_matches(rows, tmp_path / "results.jsonl") == rows
    out = tmp_path / "m" / "out"
    outside = tmp_path / "outside.txt"
    outside.write_text("keep")
    out.mkdir(parents=True)
    (out / "m.replay.jsonl").symlink_to(outside)  # an earlier link is replaced, never written through
    _, _, target = league_match(tmp_path / "m", monkeypatch)
    assert not target.is_symlink() and outside.read_text() == "keep"
    assert json.loads(target.read_text().splitlines()[0])["kind"] == "header"
    assert league._export_replay(NS(), "canonical.jsonl", out / "m.jsonl") is None  # only an episode-* name has a sibling


def test_a_stale_capture_never_merges_into_a_retry(tmp_path, monkeypatch):
    """Two fresh containers, same key, seed and start (so the same start MAC), one host output directory. The retry runs
    with capture off and a different world: gold 601, not 101. Nothing is deleted; the old capture never merges because
    its frames' fingerprints match none of the retry's signed slices."""
    out = tmp_path / "out"
    league_match(tmp_path / "first", monkeypatch, out=out)
    stale = (out / "m.replay.jsonl").read_bytes()
    assert b'"gold":101' in stale
    league_match(tmp_path / "retry", monkeypatch, capture=False, world=World(gold=600), out=out)
    first, retry = (next((tmp_path / d / "data").glob("episode-*.jsonl")) for d in ("first", "retry"))
    assert json.loads(first.read_text().splitlines()[0])["mac"] == json.loads(retry.read_text().splitlines()[0])["mac"]
    assert (out / "m.replay.jsonl").read_bytes() == stale  # left in place
    _, rejected = rv.build([out], tmp_path / "site", key=KEY)
    built = _rows(tmp_path / "site" / "m.replay.jsonl")
    page = _page(tmp_path / "site" / "m.html")
    golds = {f["players"].get(p, {}).get("gold") for frames in (built[1:], page["frames"]) for f in frames for p in "12"}
    assert rejected == [] and not golds & {101, 102} and [x["kind"] for x in built[0]["sources"]] == ["episode"]


def _page(path):
    return json.loads(path.read_text().split('type="application/json">', 1)[1].split("</script>", 1)[0])


def _capture_header(**changes):
    keys = sorted(replay_capture.HEADER_KEYS)
    return json.dumps({**dict.fromkeys(keys), "kind": "header", "format": 1, **changes}) + "\n"


@pytest.mark.parametrize("case", ["user_notes", "user_notes_capture_off", "format_true", "hard_link", "outside_link", "capture"])
def test_the_export_replaces_only_a_link_or_an_exact_capture_header(tmp_path, monkeypatch, capsys, case):
    """Never deleted, never written through: a file that is not exactly an earlier capture is left as it is."""
    out = tmp_path / "m" / "out"
    out.mkdir(parents=True)
    target, other = out / "m.replay.jsonl", tmp_path / "other.jsonl"
    if case.startswith("user_notes"):
        target.write_text('{"kind":"header","format":1,"document":"user notes"}\nmy plain text notes\n')
    elif case == "format_true":
        target.write_text(_capture_header(format=True) + "notes\n")
    elif case == "hard_link":
        signed_episode(other)
        os.link(other, target)
    elif case == "outside_link":
        other.write_text("keep")
        target.symlink_to(other)
    else:
        target.write_text(_capture_header())
    before, kept = target.read_bytes(), other.read_bytes() if other.exists() else None
    result, _, _ = league_match(tmp_path / "m", monkeypatch, capture=case != "user_notes_capture_off")
    assert result["status"] == "finished" and (other.read_bytes() if other.exists() else None) == kept
    if case in ("outside_link", "capture"):  # replaced by this run's capture; a link is detached, never followed
        assert not target.is_symlink() and _rows(target)[0]["kind"] == "header" and len(_rows(target)) == 4
    else:
        assert target.read_bytes() == before
        if case != "user_notes_capture_off":
            assert "replay export skipped: m.replay.jsonl is not a replay file; left untouched" in capsys.readouterr().err
    if case == "hard_link":
        assert verify(other, KEY)["valid"]


def test_the_export_finds_a_capture_that_appears_late(tmp_path, monkeypatch):
    """The writer reads the ground before its first line: the replay dir exists from setup, and a missing dir or file
    is retried until the deadline instead of ending the export."""
    gate = threading.Event()
    real = replay_capture.static_layer
    monkeypatch.setattr(replay_capture, "static_layer", lambda pid: (gate.wait(5), real(pid))[1])
    monkeypatch.setattr(league, "REPLAY_WAIT", 5.0)
    threading.Timer(0.6, gate.set).start()  # the first ground read ends well after the episode is exported
    result, _, target = league_match(tmp_path / "m", monkeypatch)
    assert result["status"] == "finished" and [r["slice"] for r in _rows(target) if r["kind"] == "frame"] == [0, 1, 2]
    source = tmp_path / "replay-x.jsonl"
    capture = replay_capture.ReplayCapture(source, None, {}, 1, None)
    capture.frame(0, {"tick": 1, "state": [{}, {}]}, None)
    capture.close(timeout=5)
    calls = []

    def replays(directory, timeout=None):  # docker cp of a dir that does not exist yet fails, twice
        calls.append(timeout)
        if len(calls) < 3:
            raise FileNotFoundError("no such directory")
        directory.mkdir()
        shutil.copyfile(source, directory / source.name)
    league._export_replay(NS(replays=replays), "episode-x.jsonl", tmp_path / "late.jsonl", 0)
    assert len(calls) == 3 and (tmp_path / "late.replay.jsonl").read_bytes() == source.read_bytes()


def test_the_wait_is_a_hard_deadline(tmp_path, monkeypatch):
    """Each docker cp gets the remaining time as its timeout; a copy that hangs ends at the deadline, not after it."""
    monkeypatch.setattr(league, "REPLAY_WAIT", 0.5)
    timeouts = []

    def replays(directory, timeout=None):  # behaves like subprocess.run(timeout=...): a hung copy is killed in time
        timeouts.append(timeout)
        time.sleep(3.2 if timeout is None else min(timeout, 3.2))
        raise subprocess.TimeoutExpired("docker cp", timeout)
    started = time.perf_counter()
    league._export_replay(NS(replays=replays), "episode-x.jsonl", tmp_path / "m.jsonl", 0)
    assert time.perf_counter() - started < 0.9 and all(0 < t <= 0.5 for t in timeouts)
    from env import container
    seen = {}
    monkeypatch.setattr(container.subprocess, "run", lambda cmd, **kw: seen.update(kw))
    # unbound on a stand-in: a real BridgeContainer registers an atexit close that would call docker
    container.BridgeContainer.replays(NS(owned=True, name="x"), tmp_path / "stage", timeout=0.25)
    assert seen["timeout"] == 0.25


class FakeClock:
    """Stands in for league.time: perf_counter reads it, sleep advances it, so deadline tests don't race the host."""

    def __init__(self):
        self.now = 0.0

    def perf_counter(self):
        return self.now

    def sleep(self, seconds):
        self.now += seconds


@pytest.mark.parametrize("check, cleanup, room", [(0.4, 0.0, 0.0), (0.0, 0.4, 0.0), (0.0, 0.0, 0.2)])
def test_no_copy_starts_at_or_after_the_deadline(tmp_path, monkeypatch, check, cleanup, room):
    """A slow coverage check, cleanup or disk-space check around a staged, incomplete capture never starts a copy late."""
    clock, starts, checks, real_rmtree = FakeClock(), [], [], shutil.rmtree
    monkeypatch.setattr(league, "time", clock)
    monkeypatch.setattr(replay_capture, "has_room", lambda *a: clock.sleep(room) or True)
    monkeypatch.setattr(league, "REPLAY_WAIT", 0.6)
    monkeypatch.setattr(league, "_is_replay", lambda p: True)
    monkeypatch.setattr(league, "_covers", lambda p, s: checks.append(clock.sleep(check)) and False)
    monkeypatch.setattr(shutil, "rmtree", lambda *a, **kw: (clock.sleep(cleanup), real_rmtree(*a, **kw)))

    def replays(directory, timeout=None):
        starts.append((clock.now, timeout))
        directory.mkdir(parents=True)
        (directory / "replay-x.jsonl").write_text(f"{len(starts)}\n")
        clock.sleep(0.1)
    league._export_replay(NS(replays=replays), "episode-x.jsonl", tmp_path / "m.jsonl", 5)
    assert checks and starts and all(at < 0.6 and timeout > 0 for at, timeout in starts), starts
    assert (tmp_path / "m.replay.jsonl").read_text() == f"{len(starts)}\n"  # the newest staged copy is exported


def test_a_failed_retry_keeps_the_earlier_staged_copy(tmp_path, monkeypatch):
    clock, calls = FakeClock(), []
    monkeypatch.setattr(league, "time", clock)
    monkeypatch.setattr(league, "REPLAY_WAIT", 3.0)
    monkeypatch.setattr(league, "_is_replay", lambda p: True)
    monkeypatch.setattr(league, "_covers", lambda p, s: False)

    def replays(directory, timeout=None):
        calls.append(timeout)
        clock.sleep(0.1)
        if len(calls) > 1:  # the retry dies mid-copy, leaving a torn file behind
            directory.mkdir(parents=True)
            (directory / "replay-x.jsonl").write_text("torn")
            raise subprocess.TimeoutExpired("docker cp", timeout)
        directory.mkdir(parents=True)
        (directory / "replay-x.jsonl").write_text("first\n")
    league._export_replay(NS(replays=replays), "episode-x.jsonl", tmp_path / "m.jsonl", 5)
    assert len(calls) > 1 and (tmp_path / "m.replay.jsonl").read_text() == "first\n"


def test_coverage_reads_only_the_tail(tmp_path):
    path = tmp_path / "replay-x.jsonl"
    path.write_text('{"kind":"header"}\n' + '{"kind":"frame","slice":0}\n' + '{"kind":"frame","slice":3}\n{"kind":"fr')
    assert league._covers(path, 3) and not league._covers(path, 4)
    path.write_text('{"kind":"header"}\n{"kind":"capture_end","reason":"match_size"}\n')
    assert league._covers(path, 9)


@pytest.mark.parametrize("content", ["", '{"kind":"hea'])
def test_a_torn_replay_header_never_blocks_resume_and_is_left_alone(tmp_path, monkeypatch, capsys, content):
    rows = league.schedule(["a", "b"], [1])
    (tmp_path / (rows[0]["match_id"] + ".replay.jsonl")).write_text(content)
    assert league._pending_matches(rows, tmp_path / "results.jsonl") == rows
    out = tmp_path / "m" / "out"
    out.mkdir(parents=True)
    (out / "m.replay.jsonl").write_text(content)
    result, _, target = league_match(tmp_path / "m", monkeypatch)
    assert result["status"] == "finished" and target.read_text() == content
    assert "replay export skipped: m.replay.jsonl is not a replay file; left untouched" in capsys.readouterr().err


def test_the_export_waits_for_the_writer_to_reach_the_last_signed_slice(tmp_path, monkeypatch):
    """docker cp copies the replay dir as it is; a writer still busy after the match keeps the export waiting (bounded)."""
    gate = threading.Event()
    replay_files(monkeypatch, lambda line, real: (gate.wait(10), real(line))[1])
    monkeypatch.setattr(league, "REPLAY_WAIT", 5.0)
    threading.Timer(0.6, gate.set).start()  # the writer is released well after the episode is exported
    result, _, target = league_match(tmp_path / "m", monkeypatch)
    rows = _rows(target)
    assert result["status"] == "finished" and [r["slice"] for r in rows if r["kind"] == "frame"] == [0, 1, 2]
    gate.clear()  # a writer that never catches up costs at most REPLAY_WAIT, then the export goes on without it
    monkeypatch.setattr(league, "REPLAY_WAIT", 0.3)
    started = time.perf_counter()
    result, _, target = league_match(tmp_path / "stuck", monkeypatch)
    assert result["status"] == "finished" and not target.exists() and time.perf_counter() - started < 3
    gate.set()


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
    capture = replay_capture.ReplayCapture(path, 1, {}, 1, None)
    snapshot = {"tick": 1, "state": [{}, {}]}
    forts = {1: {("wall", 5, 6): 7, ("building", 9, 1): 3}, 2: {("wall", 1, 2): 7}}
    capture.frame(0, snapshot, None, forts)
    capture.frame(1, snapshot, None, forts)
    capture.frame(2, snapshot, None, {**forts, 2: {}})
    capture.close(timeout=5)
    header, *frames = [json.loads(line) for line in path.read_text().splitlines()]
    static = header["static"]
    assert len(static["terrain"]) == len(static["elevation"]) == side
    assert static["terrain"][0][:4] == "~T^ " and static["terrain"][1][:2] == ".." and set(map(len, static["terrain"])) == {side}
    assert static["elevation"][0][:4] == "0f0 "
    assert frames[0]["walls"] == {"1": [[5, 6]], "2": [[1, 2]]} and "walls" not in frames[1]
    assert frames[2]["walls"] == {"1": [[5, 6]], "2": []}


# ---- 3. render: build validates the unsigned capture before anything renders; raw captures too

def _sources(root, monkeypatch):
    _, rows, _ = play(root / "run", monkeypatch)
    src = root / "src"
    src.mkdir()
    (src / "m.jsonl").write_bytes(next((root / "run").glob("episode-*.jsonl")).read_bytes())
    return src, rows


def test_build_merges_capture_world_with_episode_orders(tmp_path, monkeypatch):
    src, rows = _sources(tmp_path, monkeypatch)
    (src / "m.replay.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows))
    _, rejected = rv.build([src], tmp_path / "out", key=KEY)
    out = [json.loads(line) for line in (tmp_path / "out" / "m.replay.jsonl").read_text().splitlines()]
    assert rejected == [] and [s["kind"] for s in out[0]["sources"]] == ["episode", "capture"]
    assert out[0]["types"]["lord"]["max_hp"] == 100 and out[0]["gaps"] == [rv.OWNER_GAP, "no terrain layer"]
    assert out[1]["commands"] and out[1]["units"] and out[-1]["crew"] == {"3": [2, 4]}
    data = rv.render_match(tmp_path / "out" / "m.replay.jsonl", tmp_path / "page.html")
    assert data["header"]["types"]["catapult"]["class"] == "siege"
    raw = rv.render_match(src / "m.replay.jsonl", tmp_path / "raw.html")  # a raw capture renders alone, validated
    assert (raw["header"]["match"], raw["header"]["scenario"]) == ("m", None)  # "fixture" is no scenario in this repo
    assert len(raw["frames"]) == 3 and raw["frames"][0]["commands"] == [] and rv.RAW_GAP in raw["header"]["gaps"]


def _tamper(rows, slot):
    head, f = rows[0], rows[1]
    {
        "gaps": lambda: head.update(gaps=[CANARY]),
        "header_extra": lambda: head.update(scenario=CANARY, note=CANARY),
        "static": lambda: head.update(static={"terrain": [CANARY] * 400, "elevation": None}),
        "housing": lambda: f["players"]["1"].update(housing=CANARY),
        "rations": lambda: f["players"]["1"].update(rations=CANARY),
        "player_key": lambda: f["players"]["1"].update(note=1),
        "seat": lambda: f["players"].update({CANARY: {"gold": 1}}),
        "crew_extra": lambda: f["crew"]["3"].append(CANARY),
        "unit_extra": lambda: f["units"][0].append(CANARY),
        "unit_name": lambda: f["units"][0].__setitem__(2, "canary_7c1e"),
        "unit_mixed_id": lambda: f["units"][0].__setitem__(0, "1"),
        "building_extra": lambda: f["buildings"][0].append(CANARY),
        "walls": lambda: f.update(walls={"1": [[1, CANARY]]}),
        "fingerprint": lambda: [r.update(fingerprint="0" * 64) for r in rows[1:]],  # another state: no slice matches
    }[slot]()


@pytest.mark.parametrize("slot", ["gaps", "header_extra", "static", "housing", "rations", "player_key", "seat", "crew_extra",
                                  "unit_extra", "unit_name", "unit_mixed_id", "building_extra", "walls", "fingerprint"])
def test_unsigned_capture_text_never_reaches_a_public_file(tmp_path, monkeypatch, slot):
    src, rows = _sources(tmp_path, monkeypatch)
    _tamper(rows, slot)
    (src / "m.replay.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows))
    _, rejected = rv.build([src], tmp_path / "out", key=KEY)
    assert rejected == []
    for public in ("m.replay.jsonl", "m.html", "index.html"):
        text = (tmp_path / "out" / public).read_text()
        assert "CANARY" not in text and "canary_7c1e" not in text and "worker-host" not in text
    out = json.loads((tmp_path / "out" / "m.replay.jsonl").read_text().splitlines()[0])
    if slot not in ("header_extra", "gaps"):  # a header the viewer regenerates anyway; everything else falls back
        assert [s["kind"] for s in out["sources"]] == ["episode"]
    if slot in ("header_extra", "gaps"):
        assert out["gaps"] == [rv.OWNER_GAP, "no terrain layer"]
    with pytest.raises(ValueError) if slot not in ("header_extra", "gaps", "fingerprint") else _nothing():
        rv.render_match(src / "m.replay.jsonl", tmp_path / "raw.html")  # raw rendering validates the same way
    if (tmp_path / "raw.html").exists():
        assert "CANARY" not in (tmp_path / "raw.html").read_text()


@pytest.mark.parametrize("slot", ["gaps", "housing", "scenario", "map", "seats", "sources", "outcome", "commands", "events",
                                  "event_codes", "verified"])
@pytest.mark.parametrize("discriminator", [False, True])
def test_render_and_index_validate_every_replay_file(tmp_path, monkeypatch, slot, discriminator):
    """The CLI's render and index paths validate every file, whatever its sources say; names come from this repo."""
    _, rows, _ = play(tmp_path / "run", monkeypatch)
    head, f = rows[0], rows[1]
    if not discriminator:
        head.pop("sources")
    {
        "gaps": lambda: head.update(gaps=[CANARY]),
        "housing": lambda: f["players"]["1"].update(housing=CANARY),
        "scenario": lambda: head.update(scenario="worker-host.internal"),  # a plausible code name is still not ours
        "map": lambda: head.update(map="worker-host.internal"),
        "seats": lambda: head.update(seats={"1": "worker-host.internal", "2": CANARY}),
        "sources": lambda: head.update(sources=[{"kind": "episode", "file": CANARY, "verified": True}]),
        "outcome": lambda: head.update(outcome={"winner": 1, "reason": CANARY, "error": CANARY}),
        "commands": lambda: f.update(commands=[[1, "build", {"building": "hovel", "x": 1, "y": 1, "note": CANARY}, True, None]]),
        "events": lambda: f.update(events=[{"type": "match_alert", "player": 1, "text": CANARY}]),
        "event_codes": lambda: f.update(events=[{"type": "build_refused", "player": 1, "reason": "private_canary",
                                                 "building": "worker_host"}]),  # code-shaped, but not codes the bridge emits
        "verified": lambda: head.update(sources=[{"kind": "episode", "verified": True}]),  # self-asserted
    }[slot]()
    site = tmp_path / "site"
    site.mkdir()
    (site / "m.replay.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows))
    malformed = slot in ("housing", "commands", "events", "event_codes")
    with pytest.raises(ValueError) if malformed else _nothing():
        rv.main(["render", str(site / "m.replay.jsonl"), "-o", str(site / "page.html")])
    assert rv.main(["index", str(site)]) == int(malformed)  # a malformed file is listed as rejected, never rendered
    for page in site.glob("*.html"):
        text = page.read_text()
        assert not any(c in text for c in ("CANARY", "worker-host", "worker_host", "private_canary", "/proc")), page.name
    if not malformed:
        assert not any(x.get("verified") for x in _page(site / "page.html")["header"]["sources"])


def test_a_keyless_build_validates_like_render(tmp_path, monkeypatch):
    """Only rows from a MAC checked in this run skip validation: a keyless build of a changed episode does not."""
    src, _ = _sources(tmp_path, monkeypatch)
    rows = (src / "m.jsonl").read_text().splitlines()
    start = json.loads(rows[0])
    start["scenario_name"] = "worker-host.internal"  # the MAC no longer matches
    (src / "m.jsonl").write_text("\n".join([json.dumps(start)] + rows[1:]) + "\n")
    _, rejected = rv.build([src], tmp_path / "keyless")
    assert rejected == []
    for page in ("m.html", "index.html", "m.replay.jsonl"):  # the public replay file too, not only the pages
        assert "worker-host" not in (tmp_path / "keyless" / page).read_text(), page
    assert _page(tmp_path / "keyless" / "m.html")["header"]["sources"] == [{"kind": "episode"}]
    _, rejected = rv.build([src], tmp_path / "keyed", key=KEY)
    assert [name for name, _ in rejected] == ["m.jsonl"]


class _nothing:
    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


def test_build_survives_a_torn_capture(tmp_path, monkeypatch):
    src, rows = _sources(tmp_path, monkeypatch)
    (src / "m.replay.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows)[:-20])  # torn mid-row
    _, rejected = rv.build([src], tmp_path / "out", key=KEY)
    out = [json.loads(line) for line in (tmp_path / "out" / "m.replay.jsonl").read_text().splitlines()]
    assert rejected == [] and [s["kind"] for s in out[0]["sources"]] == ["episode"] and out[1]["commands"]


def test_static_layer_gives_the_off_map_band_its_own_glyph(monkeypatch):
    side = memory.MAP_SIDE
    logic = array.array("i", [memory.L_LAND] * memory.N_TILES)
    for y in range(side):  # rows of 201 tiles: x 0-2 and 198-200 lie outside a smaller map; row 10 has a river at the edge
        for x in (*range(3), *range(198, 201), *(range(3, 12) if y == 10 else ())):
            logic[y * 201 + x] = 0
    terrain = NS(logic=logic, logic2=array.array("B", [0] * memory.N_TILES), height=array.array("B", [0] * memory.N_TILES),
                 row_start=[y * 201 for y in range(side)], row_lo=[y * 201 for y in range(side)],
                 row_hi=[y * 201 + 201 for y in range(side)])
    monkeypatch.setattr(memory, "Terrain", lambda pid: terrain)
    static = replay_capture.static_layer(1)
    assert static["terrain"][5] == "   " + "." * 195 + " " * (side - 198)
    assert static["terrain"][10] == "   " + "~" * 9 + "." * 186 + " " * (side - 198)  # the river stays water
    assert static["elevation"][5] == "   " + "0" * 195 + " " * (side - 198)
