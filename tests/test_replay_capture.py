"""Live replay capture is on by default, inert and fail-open. Fixture worlds, fake model; no game, Docker or network."""
import array
import datetime
import json
import os
import pathlib
import shutil
import socket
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


class World:
    """A paused two-seat game that records every action and state read with its tick; the match ends at tick 30."""

    def __init__(self, outcome=None, fail_at=None, defer=0):
        self.tick, self.budget, self.events, self.actions = 0, 600, [], []
        self.outcome = outcome or {"winner": 1, "reason": "lord dead"}
        self.fail_at, self.defer = fail_at, defer

    def state(self, player):
        self.actions.append(("state", player, self.tick))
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
    assert header["static"] == {"terrain": None, "elevation": None}  # a fixture world has no process memory
    assert header["episode_mac"] == json.loads(on["signed"].splitlines()[0])["mac"]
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


def test_a_failed_static_read_costs_only_the_backdrop(tmp_path, monkeypatch):
    monkeypatch.setattr(memory, "Terrain", raising(OSError("/proc/1/mem")))
    capture = replay_capture.ReplayCapture(tmp_path / "replay-x.jsonl", 1, {}, 1, None, "mac")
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

def test_frames_and_matches_are_bounded_with_markers(tmp_path, monkeypatch):
    path = tmp_path / "replay-x.jsonl"
    capture = replay_capture.ReplayCapture(path, None, {}, 1, None, "mac")
    big = {"tick": 1, "state": [{"units": [{"id": i, "type": "archer", "x": 1, "y": 1, "hp": 1} for i in range(200)]}, {}]}
    small = {"tick": 1, "state": [{}, {}]}
    monkeypatch.setattr(replay_capture, "MAX_FRAME_BYTES", 2000)
    capture.frame(0, big, None)
    capture.frame(1, small, None)
    monkeypatch.setattr(replay_capture, "MAX_MATCH_BYTES", capture.size + 400)
    for s in range(2, 10):
        capture.frame(s, small, None)
    capture.close(timeout=5)
    rows = [json.loads(line) for line in path.read_text().splitlines()]
    assert rows[1] == {"kind": "dropped", "slice": 0, "reason": "frame_size"} and rows[2]["kind"] == "frame"
    assert rows[-1] == {"kind": "capture_end", "slice": rows[-1]["slice"], "reason": "match_size"}
    assert sum(r["kind"] == "capture_end" for r in rows) == 1


def test_a_stalled_writer_drops_frames_and_never_blocks(tmp_path, monkeypatch):
    gate = threading.Event()
    replay_files(monkeypatch, lambda line, real: (gate.wait(10), real(line))[1])
    monkeypatch.setattr(replay_capture, "QUEUE_FRAMES", 1)
    capture = replay_capture.ReplayCapture(tmp_path / "replay-x.jsonl", None, {}, 1, None, "mac")
    started = time.perf_counter()
    for s in range(6):
        capture.frame(s, {"tick": s, "state": [{}, {}]}, None)
        time.sleep(0.02)  # let the writer take the first line and stall on it
    capture.finish()
    assert time.perf_counter() - started < 2  # six frames and finish() never waited for the stalled write
    gate.set()
    capture.thread.join(5)
    rows = [json.loads(line) for line in (tmp_path / "replay-x.jsonl").read_text().splitlines()]
    kept = [r["slice"] for r in rows if r["kind"] == "frame"]
    assert kept[0] == 0 and len(kept) < 6 and not capture.thread.is_alive()


# ---- 2/4. run_match with the real referee: storage failures and a slow writer never change the result

def league_match(root, monkeypatch, *, capture=True, max_seconds=None, costs=(0.0,), replays=None, wait=5):
    """run_match against an in-process referee. Each turn advances a controlled clock by the next cost."""
    for d in ("data", "replay", "out"):
        (root / d).mkdir(parents=True, exist_ok=True)
    if capture:
        monkeypatch.delenv(replay_capture.CAPTURE_ENV, raising=False)
    else:
        monkeypatch.setenv(replay_capture.CAPTURE_ENV, "0")
    ref = MatchReferee(World(), SCENARIO, 1, KEY, root / "data", replay_dir=root / "replay")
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

        def replays(self, directory):
            if ref.capture is not None:
                ref.capture.thread.join(wait)  # docker cp runs after the writer has drained, as in the container
            if replays:
                replays()
            shutil.copytree(root / "replay", pathlib.Path(directory) / "bench-replay")
    import env.container
    monkeypatch.setattr(env.container, "BridgeContainer", Container)
    row = {"match_id": "m", "scenario": "s", "seed": 1, "p1": "nop", "p2": "cpu"}
    out = {}

    def run():
        try:
            out["result"] = league.run_match(row, root / "out" / "m.jsonl", max_seconds=max_seconds)[0]
        except Exception as exc:
            out["error"] = exc
    worker = threading.Thread(target=run, daemon=True)
    worker.start()
    worker.join(10)
    assert not worker.is_alive(), "run_match blocked on replay capture"
    ref.log.close()
    if "error" in out:
        raise out["error"]
    episode = root / "out" / "m.jsonl"
    return out["result"], episode.read_bytes(), root / "out" / "m.replay.jsonl"


def test_a_slow_writer_never_changes_which_turns_run(tmp_path, monkeypatch):
    """Turn one takes 990 ms of a one-second limit: capture off finishes in three slices, so capture on must too."""
    off, off_episode, _ = league_match(tmp_path / "off", monkeypatch, capture=False, max_seconds=1.0, costs=(0.99,))
    assert off["status"] == "finished" and off["outcome"]["winner"] == 1
    gate = threading.Event()
    replay_files(monkeypatch, lambda line, real: (gate.wait(30), real(line))[1])  # every replay write stalls
    try:
        on, on_episode, _ = league_match(tmp_path / "slow", monkeypatch, max_seconds=1.0, costs=(0.99,), wait=0.1)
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
    order, real = [], shutil.copyfile
    monkeypatch.setattr(shutil, "copyfile", lambda src, dst, **kw: (order.append(pathlib.Path(dst).name), real(src, dst, **kw))[1])
    result, _, target = league_match(tmp_path / "m", monkeypatch)
    assert result["status"] == "finished" and target.exists()
    assert order.index("m.jsonl") < min(i for i, name in enumerate(order) if name.startswith(".replay-"))
    monkeypatch.setattr(shutil, "copyfile", lambda src, dst, **kw: (_ for _ in ()).throw(OSError(28, "quota"))
                        if pathlib.Path(dst).name == "m.jsonl" else real(src, dst, **kw))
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
    assert league._replaceable(tmp_path / "direct" / "out" / "m.replay.jsonl") is False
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
    capture = replay_capture.ReplayCapture(path, 1, {}, 1, None, "mac")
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
    assert len(raw["frames"]) == 3 and raw["header"]["scenario"] == "fixture" and raw["frames"][0]["commands"] == []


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
        "stale_episode": lambda: head.update(episode_mac="0" * 64),
    }[slot]()


@pytest.mark.parametrize("slot", ["gaps", "header_extra", "static", "housing", "rations", "player_key", "seat", "crew_extra",
                                  "unit_extra", "unit_name", "unit_mixed_id", "building_extra", "walls", "stale_episode"])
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
    with pytest.raises(ValueError) if slot not in ("header_extra", "gaps", "stale_episode") else _nothing():
        rv.render_match(src / "m.replay.jsonl", tmp_path / "raw.html")  # raw rendering validates the same way
    if (tmp_path / "raw.html").exists():
        assert "CANARY" not in (tmp_path / "raw.html").read_text()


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
