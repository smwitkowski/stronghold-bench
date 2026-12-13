"""Private timing capture is opt-in and inert. Synthetic turns, fake clocks; no game, model or network."""
import json
import re
import struct
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
from threading import Condition, Event
from types import SimpleNamespace as NS

import pytest
from starlette.testclient import TestClient

from bridge import game, memory, rpc_timing
from bridge.errors import GameError
from bridge.referee import MatchReferee
from bridge.server import create_app
from env import opponents
from eval import server_timing, trace_timing


@pytest.fixture(autouse=True)
def _capture_env(monkeypatch):
    """Tests pick capture explicitly; an operator's opt-out must not leak in."""
    monkeypatch.delenv(opponents.TIMING_CAPTURE_ENV, raising=False)


def referee(path):
    world = NS(tick=0, budget=600, state=lambda player: {"tick": 0}, look=lambda x, y, player: {"x": x, "y": y})
    ref = MatchReferee(world, {}, 1, b"fixture", path)
    ref.player = lambda request: {"a": 1, "b": 2}.get(request.headers.get("seat"))
    return ref


def install_sites(ref, monkeypatch, probe):
    # The real menu check and candidate callback, with no game or process memory.
    planner = game.Game.__new__(game.Game)
    planner.finished = planner.rt_runout = planner.game_over = False
    planner.pid, planner.level, planner.menu = None, 5, True
    planner._mvm_paused = True
    planner._pending = planner._pending_walls = []
    planner.building_names = ["armory", "hunters_post", "quarry"]
    planner._home = lambda player: (10, 10)

    def sites(building, limit, near, taken, accept, **kwargs):
        return [x for x in (1, 2) if accept(x, 4)]

    planner._terrain_snapshot = NS(find_sites=sites)
    ref.game.find_sites = planner.find_sites
    ref.keeps = {1: (10, 10), 2: (90, 90)}
    monkeypatch.setattr(game, "game_refuses", probe)


# ---- server: HTTP replies and the signed log

def test_server_capture_off_and_on_keep_http_replies_and_signed_log_bytes(tmp_path, monkeypatch):
    def probe(building, x, y, pid, menu, player):
        if building == "hunters_post":
            return game.HIDDEN
        return 9 if x == 2 else None

    def drive(timings, path):
        ref = referee(path)
        install_sites(ref, monkeypatch, probe)
        with TestClient(create_app(ref, timings=timings)) as client:
            responses = [
                client.post("/api/state", json={}),
                client.post("/api/state", headers={"seat": "a"}, json=[]),
                client.post("/api/find_sites", headers={"seat": "a"}, json={"building": "armory"}),
                client.post("/api/find_sites", headers={"seat": "b"}, json={"building": "hunters_post"}),
                client.post("/api/trade", headers={"seat": "a"}, json={"private": "payload"}),
                client.post("/api/look", headers={"seat": "b"}, json={"x": 3, "y": 4}),
            ]
        ref.log.close()
        return [(r.status_code, r.headers.get("content-type"), r.content) for r in responses], ref.log.path.read_bytes()

    # Off is main's path: no hook may even read the clock.
    with monkeypatch.context() as patch:
        patch.setattr(rpc_timing, "perf_counter_ns", lambda: pytest.fail("timing was not requested"))
        ordinary = drive(None, tmp_path / "off")
    coarse, detailed = rpc_timing.ServerTimings(), rpc_timing.ServerTimings(include_probes=True)
    assert drive(coarse, tmp_path / "coarse") == ordinary
    responses, signed = drive(detailed, tmp_path / "detailed")
    assert (responses, signed) == ordinary
    assert [x[0] for x in responses] == [401, 400, 200, 400, 400, 200]
    assert json.loads(responses[2][2]) == [1]
    assert all("probes" not in r and "candidates" not in r for r in coarse.records)
    records = list(detailed.records)
    assert len(records) == 4  # Unauthenticated and malformed bodies never reach the log.
    assert records[0]["probes"] == 2
    assert 0 <= records[0]["region_ns"] <= records[0]["search_started_ns"] - records[0]["acquired_ns"]
    assert 0 <= records[0]["probe_ns"] <= records[0]["search_ns"]
    assert "search_ns" in records[1] and "probes" not in records[1]  # Hidden by the menu check.
    assert "search_ns" not in records[2] and "search_ns" not in records[3]
    for record in records:
        entry = json.loads(signed.splitlines()[record["input_seq"]])
        assert entry["kind"] == "input"
        assert record["input_digest"] == sha256(entry["mac"].encode()).hexdigest()
        assert all(type(v) is int for k, v in record.items() if k != "input_digest")
        times = [record[key + "_ns"] for key in ("arrived", "dispatched", "worker", "waiting", "acquired", "returned")]
        assert times == sorted(times) and times[0] >= 0
    assert "payload" not in json.dumps(records)
    assert b"input_digest" not in b"".join(r[2] for r in responses) and b"input_digest" not in signed


def test_end_turn_streams_without_capture(tmp_path):
    ref = referee(tmp_path)
    capture = rpc_timing.ServerTimings(include_probes=True)
    ref.call = lambda *args: {"streamed": rpc_timing.current.get() is None}
    with TestClient(create_app(ref, timings=capture)) as client:
        assert client.post("/api/end_turn", headers={"seat": "a"}).json() == {"streamed": True}
    assert not capture.records
    ref.log.close()


@pytest.mark.parametrize("search_seat", ["a", "b"])
@pytest.mark.parametrize("building, peer_cmd", [("armory", "look"), ("quarry", "build")])
def test_simultaneous_seats_measure_condition_wait_without_changing_scope(
        tmp_path, monkeypatch, search_seat, building, peer_cmd):
    entered, waiting = Event(), Event()

    class ObservedCondition(Condition):
        def __enter__(self):
            if entered.is_set():
                waiting.set()
            return super().__enter__()

    def probe(building, x, y, pid, menu, player):
        if x == 1:
            entered.set()
            assert waiting.wait(5)

    ref = referee(tmp_path)
    ref.condition = ObservedCondition()
    install_sites(ref, monkeypatch, probe)
    ref.game.build = lambda building, x, y, player: {}
    capture = rpc_timing.ServerTimings(include_probes=True)
    peer = "b" if search_seat == "a" else "a"
    peer_args = {"x": 1, "y": 2}
    if peer_cmd == "build":
        coord = 80 if peer == "b" else 20
        peer_args = {"building": "hovel", "x": coord, "y": coord}
    with TestClient(create_app(ref, timings=capture)) as client, ThreadPoolExecutor(2) as pool:
        search = pool.submit(client.post, "/api/find_sites", headers={"seat": search_seat}, json={"building": building})
        assert entered.wait(5)
        other = client.post("/api/" + peer_cmd, headers={"seat": peer}, json=peer_args)
        assert other.status_code == search.result(timeout=5).status_code == 200
        if peer_cmd == "build":
            assert other.json() == {"queued": True, "queue_order": 0}
    ref.log.close()
    first, second = sorted(capture.records, key=lambda x: x["input_seq"])
    assert first["probes"] == 2 and "probes" not in second  # Each seat's span stays its own.
    end = first["search_started_ns"] + first["search_ns"]
    assert first["search_started_ns"] <= second["waiting_ns"] < end <= second["acquired_ns"]
    assert first["search_ns"] >= first["probe_ns"] > 0


def test_storage_is_bounded_and_failed_dispatch_releases_context(tmp_path):
    ref = referee(tmp_path)
    capture = rpc_timing.ServerTimings(capacity=1)
    with pytest.raises(ValueError):
        rpc_timing.ServerTimings(capacity=0)
    with pytest.raises(ValueError):
        rpc_timing.ServerTimings(include_probes="false")
    with pytest.raises(GameError):  # Fails before the log: nothing to join, nothing kept.
        capture.dispatch(capture.origin, capture.origin, ref.call, 1, "health", [])
    assert not capture.records and rpc_timing.current.get() is None
    for _ in range(2):  # Logged, then rejected: kept, and the second evicts the first.
        with pytest.raises(GameError):
            capture.dispatch(capture.origin, capture.origin, ref.call, 1, "health", {"unused": True})
        assert rpc_timing.current.get() is None
    assert len(capture.records) == 1 and capture.records[0]["input_seq"] == 2
    ref.call(1, "health", {})
    assert capture.records[0]["input_seq"] == 2
    ref.log.close()


# ---- placement probes: partial acknowledgements

class Mailbox:
    box, slot = 32, 80

    def __init__(self, monkeypatch, replies, local=1):
        self.replies = iter(replies)
        self.local = local
        self.ns = 0
        self.published = []
        self.data = bytearray(96)
        mem = memory.GameMemory("fixture")
        mem._fd = 123
        mem._addresses = {"command mailbox": self.box, "placement check": self.slot}
        monkeypatch.setattr(memory, "_process_memories", {"fixture": mem})
        monkeypatch.setattr(memory, "_PLACE_SLOT", {})
        monkeypatch.setattr(memory, "os", NS(pread=self.read, pwrite=self.write))
        monkeypatch.setattr(memory, "time", NS(time=lambda: self.ns / 1e9, sleep=self.sleep))
        monkeypatch.setattr(rpc_timing, "perf_counter_ns", lambda: self.ns)

    def sleep(self, seconds):
        self.ns += round(seconds * 1e9)

    def write(self, fd, data, addr):
        self.data[addr:addr + len(data)] = data
        if addr == self.box:
            self.published.append(struct.unpack_from("<8i", self.data, self.box))
            self.busy, self.reason, self.offered = next(self.replies)
            self.ns += 5000
        return len(data)

    def read(self, fd, size, addr):
        if addr == 0x01A275DC:
            return struct.pack("<i", self.local)
        if addr == self.box:
            self.ns += 1000
            if self.busy:
                self.busy -= 1
            else:
                struct.pack_into("<iii", self.data, self.slot, self.reason is not None, self.reason or 0, self.offered)
                struct.pack_into("<i", self.data, self.box, 0)
        return bytes(self.data[addr:addr + size])


def search(path, player, capture):
    planner = game.Game.__new__(game.Game)
    planner.finished = planner.rt_runout = planner.game_over = False
    planner._mvm_paused = planner.menu = True
    planner.pid, planner.building_names = "fixture", ["armory"]
    planner._pending = planner._pending_walls = []
    planner._terrain_snapshot = NS(find_sites=lambda b, limit, near, taken, accept, **kw:
                                   [x for x in (10, 20, 30) if accept(x, 7)])
    world = NS(tick=0, budget=600, keeps={1: (10, 10), 2: (80, 80)}, find_sites=planner.find_sites)
    ref = MatchReferee(world, {}, 1, b"fixture", path)
    args = (player, "find_sites", {"building": "armory"})
    try:
        result = ref.call(*args) if capture is None else capture.dispatch(0, 0, ref.call, *args)
    finally:
        ref.log.close()
    return result, ref.log.path.read_bytes()


@pytest.mark.parametrize("player,local,tag", [(1, 1, 0), (2, 2, 2)])
def test_probe_acknowledgements_exclude_menu_check_and_keep_mailbox_order(tmp_path, monkeypatch, player, local, tag):
    baseline = None
    for detailed in (None, False, True):
        # Menu check, a refusal, accepted, a refusal after one busy read.
        box = Mailbox(monkeypatch, [(2, None, 1), (0, 0, 1), (1, None, 1), (2, None, 0)], local)
        capture = None if detailed is None else rpc_timing.ServerTimings(include_probes=detailed)
        result = search(tmp_path / str(detailed), player, capture)
        assert result[0] == [20]
        assert box.published == [(0x7F000002, x, y, 81, 4, 0, 0, tag)
                                 for x, y in [(200, 200), (10, 7), (20, 7), (30, 7)]]
        if capture is None:
            baseline = result
            continue
        assert result == baseline
        row = capture.records[0]
        if not detailed:
            assert not any(k.startswith("probe") for k in row)
            continue
        assert row["probe_acks"] == row["probes"] == 3
        assert row["probe_ack_reads"] == 6 and row["probe_first_read_acks"] == 1
        assert row["probe_ns"] <= row["search_ns"] and "_probing" not in row


def test_timeout_counts_only_completed_acknowledgements(tmp_path, monkeypatch):
    Mailbox(monkeypatch, [(0, None, 1), (0, 1, 1), (10**6, None, 1)])
    capture = rpc_timing.ServerTimings(include_probes=True)
    with pytest.raises(memory.RealGameError, match="timed out"):
        search(tmp_path, 2, capture)
    row = capture.records[0]
    assert row["probes"] == 2  # The second probe never completed its exchange.
    assert row["probe_acks"] == row["probe_ack_reads"] == row["probe_first_read_acks"] == 1
    assert rpc_timing.current.get() is None and "_probing" not in row


# ---- client: prompts, tool schemas, replies, ledger calls and transcripts

def scripted_client(batches, requests):
    replies = iter(batches)

    def create(**kwargs):
        requests.append(json.dumps(kwargs, sort_keys=True, default=str))
        reply = next(replies)
        if isinstance(reply, Exception):
            raise reply
        calls = [NS(id=str(i), function=NS(name=name, arguments=arg)) for i, (name, arg) in enumerate(reply)]
        return NS(choices=[NS(message=NS(content="", tool_calls=calls), finish_reason="tool_calls")], usage=None)

    return NS(chat=NS(completions=NS(create=create)))


class Meter:
    def __init__(self):
        self.calls = []

    def _log(self, name, *args, **kwargs):
        kwargs.pop("ts", None)
        self.calls.append((name, args, sorted(kwargs.items())))

    def reserve(self, *args, **kwargs):
        self._log("reserve", *args, **kwargs)
        return 0.0

    def record_actual(self, *args, **kwargs):
        self._log("record_actual", *args, **kwargs)
        return 0.0


def play(tmp_path, monkeypatch, clock, batches, fail_on=None):
    import time
    fake = NS(s=0.0)
    monkeypatch.setattr(time, "sleep", lambda s: setattr(fake, "s", fake.s + s))
    monkeypatch.setattr(time, "monotonic", lambda: fake.s)  # elapsed_ms and spans share one fake clock
    requests, replies, meter = [], [], Meter()
    path = tmp_path / f"{'on' if clock else 'off'}.messages.jsonl"
    bot = opponents.LLMOpponent("fixture", client=scripted_client(batches, requests), player=1, max_requests=2,
                                match_id="m", transcript_path=path, meter=meter,
                                timing_clock=(lambda: fake.s) if clock else None)

    def call(name, **args):
        fake.s += 0.004
        if name == fail_on:
            raise RuntimeError("transport dropped")
        replies.append(reply := {"ok": True, "cmd": name, "args": args})
        return reply

    error = None
    try:
        bot.step(NS(state=lambda: {"tick": 7}, _call=call))
    except RuntimeError as exc:
        error = str(exc)
    rows = [json.loads(line) for line in path.read_text().splitlines()]
    return dict(requests=requests, replies=replies, ledger=meter.calls, messages=bot.messages, error=error), rows


BATCHES = [
    json.JSONDecodeError("retry", "", 0),  # One retried attempt with backoff.
    [("note", '{"text":"private"}'), ("look", "broken"), ("look", '{"x":1,"y":2}'), ("find_sites", '{"building":"armory"}')],
    [("look", '{"x":3,"y":4}'), ("end_turn", "{}")],
]


def stripped(rows):
    return [{k: v for k, v in row.items() if k not in ("ts", "elapsed_ms", "timing_spans")} for row in rows]


def test_client_capture_off_and_on_keep_prompts_tools_replies_and_ledger(tmp_path, monkeypatch):
    off, off_rows = play(tmp_path, monkeypatch, False, BATCHES)
    on, on_rows = play(tmp_path, monkeypatch, True, BATCHES)
    assert on == off and len(off["requests"]) == 3 and off["error"] is None
    assert stripped(on_rows) == stripped(off_rows)
    assert all("timing_spans" not in row for row in off_rows)  # Off leaves the transcript as on main.
    assert "private" not in json.dumps([row["timing_spans"] for row in on_rows])
    first, second = (row["timing_spans"] for row in on_rows)
    assert [s["phase"] for s in first] == ["model", "backoff", "model", "tool", "tool"]
    assert [s["call_index"] for s in first if s["phase"] == "tool"] == [2, 3]
    assert first[1]["duration_ms"] == 1000 and [s["call_index"] for s in second[1:]] == [0]
    report = trace_timing.analyze(on_rows)
    assert report["coverage"].get("invalid_spans", 0) == 0
    assert trace_timing.analyze(off_rows)["coverage"]["missing_spans"] == 2


def test_failed_dispatch_keeps_its_span_and_the_partial_batch(tmp_path, monkeypatch):
    off, off_rows = play(tmp_path, monkeypatch, False, BATCHES, fail_on="find_sites")
    on, on_rows = play(tmp_path, monkeypatch, True, BATCHES, fail_on="find_sites")
    assert on == off and off["error"] == "transport dropped"
    assert stripped(on_rows) == stripped(off_rows) and len(on_rows) == 1
    row = on_rows[0]
    assert len(row["tool_results"]) == 3 and row["timing_spans"][-1] == {
        "phase": "tool", "offset_ms": row["timing_spans"][-1]["offset_ms"], "duration_ms": 4, "call_index": 3}
    report = trace_timing.analyze(on_rows)
    assert report["coverage"]["partial_results"] == 1


def test_client_spans_are_bounded_per_row(tmp_path, monkeypatch):
    monkeypatch.setattr(opponents, "_MAX_TIMING_SPANS", 3)
    on, rows = play(tmp_path, monkeypatch, True, BATCHES)
    assert all(len(row["timing_spans"]) <= 3 for row in rows)
    assert len(on["replies"]) == 4  # Dropped spans never drop calls.


# ---- round trip into main's offline analyzers

def test_recorder_output_round_trips_through_offline_analyzers(tmp_path, monkeypatch):
    clock = NS(ms=0)

    def probe(building, x, y, pid, menu, player):
        clock.ms += 3
        return None

    def answer(**kwargs):
        clock.ms += 8
        calls = [NS(id=str(i), function=NS(name=name, arguments=arg)) for i, (name, arg) in enumerate([
            ("note", '{"text":"private"}'), ("look", "broken"), ("find_sites", '{"building":"armory","limit":"5"}'),
            ("look", '{"x":10,"y":20}'), ("end_turn", "{}")])]
        return NS(choices=[NS(message=NS(content="", tool_calls=calls), finish_reason="tool_calls")], usage=None)

    def episode(capture, name):
        ref = referee(tmp_path / name)
        install_sites(ref, monkeypatch, probe)
        path = tmp_path / f"{name}.messages.jsonl"
        bot = opponents.LLMOpponent("fixture", client=NS(chat=NS(completions=NS(create=answer))), player=1,
                                    max_requests=1, match_id="fixture", transcript_path=path,
                                    timing_clock=(lambda: clock.ms / 1000) if capture else None)
        with TestClient(create_app(ref, timings=capture)) as http:
            def dispatch(cmd, **args):
                clock.ms += 2
                response = http.post("/api/" + cmd, headers={"seat": "a"}, json=args)
                response.raise_for_status()
                clock.ms += 1
                return response.json()

            bot.step(NS(state=lambda: dispatch("state"), _call=dispatch))
        ref.log.close()
        return ref.log.path, path, bot.messages

    monkeypatch.setattr(rpc_timing, "perf_counter_ns", lambda: clock.ms * 1_000_000)
    import time
    monkeypatch.setattr(time, "monotonic", lambda: clock.ms / 1000)  # elapsed_ms and spans share one fake clock
    capture = rpc_timing.ServerTimings(include_probes=True)
    log, transcript, messages = episode(capture, "on")
    off_log, _, off_messages = episode(None, "off")
    assert log.read_bytes() == off_log.read_bytes() and messages == off_messages
    records = json.loads(json.dumps(list(capture.records)))  # As written to and read back from JSONL.
    assert len(records) == 4  # Two automatic observations and two tool calls.
    assert "input_digest" not in transcript.read_text()
    rows = list(trace_timing.read_rows([transcript]))
    out = server_timing.analyze_episode(list(trace_timing.read_rows([log])), rows, records)
    assert out["coverage"] == {"aligned_seat_turns": 1, "aligned_calls": 2, "paired_calls": 2}
    assert out["tools"]["look"]["client_ms"] == 3
    sites = out["tools"]["find_sites"]
    assert sites["client_ms"] == 12 and sites["server_ms"] == sites["search_ms"] == 9
    assert sites["probe_ms"] == 6 and sites["probes"] == 2  # The 3 ms menu check stays separate.
    assert trace_timing.analyze(rows)["coverage"].get("invalid_spans", 0) == 0

    # Ambiguous joins pair nothing: a duplicated record, or one whose digest names another input.
    look = next(r for r in records if "search_ns" not in r and r["input_seq"] > 2)
    doubled = server_timing.analyze_episode(list(trace_timing.read_rows([log])), rows, records + [dict(look)])
    assert doubled["coverage"]["duplicate_records"] == 1 and doubled["coverage"]["paired_calls"] == 1
    forged = [dict(r, input_digest="0" * 64) if r is look else r for r in records]
    unlinked = server_timing.analyze_episode(list(trace_timing.read_rows([log])), rows, forged)
    assert unlinked["coverage"]["unlinked_records"] == 1 and unlinked["coverage"]["missing_server_spans"] == 1


# ---- a failing private clock never changes play, settlement or receipts

class _ProviderDown(Exception):
    pass


def _real_meter_turn(tmp_path, name, clock, calls, client_error=None):
    """The scripted response and real BudgetMeter of test_usage_refund_dup.py."""
    from decimal import Decimal
    from eval.league import BudgetMeter

    tmp_path = tmp_path / name
    tmp_path.mkdir()
    meter = BudgetMeter(tmp_path / "spend.jsonl", budget=10, prices={"m": [0, 1]})
    dispatched = []

    def create(**kwargs):
        if client_error is not None:
            raise client_error
        tool_calls = [NS(id=f"c{i}", function=NS(name=n, arguments=a)) for i, (n, a) in enumerate(calls)]
        usage = NS(prompt_tokens=100, completion_tokens=20, cost=None, prompt_tokens_details=None, model_extra={})
        message = NS(content="", tool_calls=tool_calls, model_extra={})
        return NS(id="gen", choices=[NS(message=message, finish_reason="tool_calls")], usage=usage)

    def call(cmd, **args):
        dispatched.append(cmd)
        if cmd == "build":
            clock.armed = True  # The next clock read lands just after an accepted tool returns.
        return {"queued": True, "queue_order": 0} if cmd == "build" else {"ok": True}

    path = tmp_path / f"{name}.messages.jsonl"
    bot = opponents.LLMOpponent("m", client=NS(chat=NS(completions=NS(create=create))), meter=meter,
                                match_id="m", transcript_path=path, timing_clock=clock if clock.on else None)
    error = None
    try:
        bot.step(NS(state=lambda: {"tick": 100}, _call=call))
    except Exception as exc:
        error = exc

    def total(kind):
        ledger = tmp_path / f"{kind}.jsonl"  # Absent when a turn aborts before reserving.
        lines = ledger.read_text().splitlines() if ledger.exists() else []
        return sum((Decimal(json.loads(line)["charge"]) for line in lines), Decimal(0))

    rows = [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []
    usage = (bot.request_count, bot.actual_prompt_tokens, bot.actual_completion_tokens, bot.actual_cost)
    return dict(error=error, usage=usage, spend=total("spend"), ledger=total("usage"), dispatched=dispatched), rows


class FailingClock:
    """time.monotonic(), except one OSError on read `fail_at` or on the read after `armed` is set."""

    def __init__(self, fail_at=None, on=True):
        self.fail_at, self.on, self.reads, self.armed, self.raised = fail_at, on, 0, False, False

    def __call__(self):
        import time
        self.reads += 1
        if self.reads == self.fail_at or self.armed:
            self.armed, self.fail_at, self.raised = False, None, True
            raise OSError("clock unavailable")
        return time.monotonic()


@pytest.mark.parametrize("fail_at", [1, 2, 3, 4], ids=["round_start", "model_start", "model_finish", "elapsed"])
def test_failing_clock_keeps_usage_and_spend_of_the_off_path(tmp_path, fail_at):
    from decimal import Decimal
    calls = [("end_turn", "{}")]
    off, _ = _real_meter_turn(tmp_path, "off", FailingClock(on=False), calls)
    clock = FailingClock(fail_at)
    out, rows = _real_meter_turn(tmp_path, "fault", clock, calls)
    assert off["error"] is None and off["usage"] == (1, 100, 20, 0.00002)
    assert off["spend"] == off["ledger"] == Decimal(20) / Decimal(1_000_000)
    assert out == off
    # A failed read drops the affected spans. Elapsed time no longer reads the private clock at all.
    assert len(rows) == 1 and ("timing_spans" in rows[0]) is (not clock.raised)


def test_failing_clock_after_an_accepted_tool_keeps_both_receipts(tmp_path):
    calls = [("build", '{"building":"hovel","x":20,"y":20}'), ("end_turn", "{}")]
    off, off_rows = _real_meter_turn(tmp_path, "off", FailingClock(on=False), calls)
    clock = FailingClock()
    out, rows = _real_meter_turn(tmp_path, "fault", clock, calls)
    assert clock.raised and out == off and out["error"] is None and out["dispatched"].count("build") == 1
    assert [r["result"] for r in rows[0]["tool_results"]] == [r["result"] for r in off_rows[0]["tool_results"]]
    assert len(rows[0]["tool_results"]) == 2 and rows[0]["tool_results"][0]["result"]["queued"] is True
    assert "timing_spans" not in rows[0]


def test_failing_clock_never_replaces_a_provider_error(tmp_path):
    down = _ProviderDown("provider down")
    off, _ = _real_meter_turn(tmp_path, "off", FailingClock(on=False), [], client_error=down)
    clock = FailingClock(3)  # Fails at model finish, while the provider error propagates.
    out, _ = _real_meter_turn(tmp_path, "fault", clock, [], client_error=down)
    assert clock.raised and off["error"] is down and out["error"] is down
    assert out == off  # The reservation settles exactly as without capture.


class JumpingClock(FailingClock):
    """Finite but absurd: 10.0 until read `jump_at` (or the read after `armed`), then float max."""

    def __call__(self):
        import sys
        self.reads += 1
        if self.reads == self.fail_at or self.armed or self.raised:
            self.armed, self.raised = False, True
            return sys.float_info.max
        return 10.0


@pytest.mark.parametrize("case", ["model_exit", "tool_exit", "provider_error"])
def test_finite_clock_overflow_never_changes_settlement_receipts_or_errors(tmp_path, case):
    """Span arithmetic on finite samples can overflow; that must drop spans, not break the turn."""
    down = _ProviderDown("provider down") if case == "provider_error" else None
    calls = [] if down else [("build", '{"building":"hovel","x":20,"y":20}'), ("end_turn", "{}")]
    off, off_rows = _real_meter_turn(tmp_path, "off", FailingClock(on=False), calls, client_error=down)
    clock = JumpingClock(3 if case != "tool_exit" else None)  # Read 3 is the model exit.
    out, rows = _real_meter_turn(tmp_path, "jump", clock, calls, client_error=down)
    assert clock.raised and out == off
    if down:
        assert out["error"] is down
    else:
        assert out["error"] is None and out["usage"] == (1, 100, 20, 0.00002)
        assert [r["result"] for r in rows[0]["tool_results"]] == [r["result"] for r in off_rows[0]["tool_results"]]
        assert len(rows[0]["tool_results"]) == 2 and "timing_spans" not in rows[0]


# ---- client capture is on by default

def test_client_capture_defaults_on_with_an_env_and_none_opt_out(monkeypatch):
    import time
    make = lambda **kw: opponents.LLMOpponent("m", client=NS(), **kw)
    assert make().timing_clock is time.monotonic
    assert make(timing_clock=None).timing_clock is None
    for value in ("0", "false", "OFF", " no "):
        monkeypatch.setenv("STRONGHOLD_TIMING_CAPTURE", value)
        assert make().timing_clock is None and make(timing_clock=lambda: 0.0).timing_clock is None
    monkeypatch.setenv("STRONGHOLD_TIMING_CAPTURE", "1")
    bot = make()
    monkeypatch.setenv("STRONGHOLD_TIMING_CAPTURE", "0")
    assert bot.timing_clock is time.monotonic  # Read once, at construction.


def _metered_http_match(tmp_path, name, monkeypatch, **opponent_kwargs):
    """One real-meter turn through the HTTP referee: a read, a build and end_turn."""
    from eval.league import BudgetMeter

    root = tmp_path / name
    root.mkdir()
    ref = referee(root)
    ref.game.build = lambda building, x, y, player: {}
    meter = BudgetMeter(root / "spend.jsonl", budget=10, prices={"m": [1, 1]})
    requests, replies = [], []
    batches = iter([[("look", '{"x":3,"y":4}'), ("build", '{"building":"hovel","x":20,"y":20}'),
                     ("end_turn", "{}")]])

    def create(**kwargs):
        requests.append(json.dumps(kwargs, sort_keys=True, default=str))
        calls = [NS(id=f"c{i}", function=NS(name=n, arguments=a)) for i, (n, a) in enumerate(next(batches))]
        usage = NS(prompt_tokens=100, completion_tokens=20, cost=None, prompt_tokens_details=None, model_extra={})
        return NS(id="gen", choices=[NS(message=NS(content="", tool_calls=calls, model_extra={}),
                                        finish_reason="tool_calls")], usage=usage)

    path = root / "m.p1.messages.jsonl"
    bot = opponents.LLMOpponent("m", client=NS(chat=NS(completions=NS(create=create))), player=1, meter=meter,
                                match_id="m", transcript_path=path, **opponent_kwargs)
    with TestClient(create_app(ref)) as http:
        def dispatch(cmd, **args):
            response = http.post("/api/" + cmd, headers={"seat": "a"}, json=args)
            replies.append((response.status_code, response.content))
            return response.json()

        bot.step(NS(state=lambda: dispatch("state"), _call=dispatch))
    ref.log.close()
    # Ledger rows carry a wall-clock ts, which differs between any two runs, capture or not.
    ledgers = {k: re.sub(rb'"ts": "[^"]*"', b'"ts": ""', (root / f"{k}.jsonl").read_bytes()) for k in ("spend", "usage")}
    rows = [json.loads(line) for line in path.read_text().splitlines()]
    return dict(requests=requests, replies=replies, signed=ref.log.path.read_bytes(), ledgers=ledgers,
                messages=bot.messages), rows


def test_default_capture_keeps_prompts_replies_signed_logs_and_ledgers_byte_identical(tmp_path, monkeypatch):
    default, default_rows = _metered_http_match(tmp_path, "default", monkeypatch)
    off, off_rows = _metered_http_match(tmp_path, "none", monkeypatch, timing_clock=None)
    monkeypatch.setenv("STRONGHOLD_TIMING_CAPTURE", "0")
    env_off, env_rows = _metered_http_match(tmp_path, "env", monkeypatch)
    assert default == off == env_off
    assert len(default["replies"]) == 4 and b'"queued":true' in default["replies"][3][1]
    assert all(r[0] == 200 for r in default["replies"]) and default["ledgers"]["usage"]
    assert stripped(default_rows) == stripped(off_rows) == stripped(env_rows)
    assert all("timing_spans" in row for row in default_rows)  # The only difference: private spans.
    assert not any("timing_spans" in row for row in off_rows + env_rows)
    assert [s["call_index"] for s in default_rows[0]["timing_spans"] if s["phase"] == "tool"] == [0, 1]


def test_spans_hold_only_fixed_numeric_fields(tmp_path, monkeypatch):
    secret = "sk-private-0123456789"
    root = tmp_path / "home" / "someone" / secret
    root.mkdir(parents=True)

    def call(cmd, **args):
        raise opponents.CrusaderError(f"refused {args} at {root}", status=400)

    batch = [("look", json.dumps({"x": 1, "y": 2, "note": secret})), ("end_turn", "{}")]
    bot = opponents.LLMOpponent("m", client=scripted_client([batch], []), player=1, match_id="m",
                                transcript_path=root / "t.messages.jsonl")
    bot.step(NS(state=lambda: {"tick": 1}, _call=call))
    row = json.loads((root / "t.messages.jsonl").read_text())
    assert secret in json.dumps(row["tool_results"])  # The transcript itself is private ...
    spans = row["timing_spans"]
    assert spans and secret not in json.dumps(spans) and "someone" not in json.dumps(spans)
    for span in spans:  # ... but spans hold only these fields.
        assert set(span) <= {"phase", "offset_ms", "duration_ms", "call_index"}
        assert span["phase"] in ("model", "backoff", "tool")
        assert all(type(v) is int for k, v in span.items() if k != "phase")


@pytest.mark.parametrize("bad", [object(), float("nan"), "self"], ids=["object", "nan", "cycle"])
def test_unserializable_spans_are_dropped_without_changing_play(tmp_path, bad):
    calls = [("look", '{"x":1,"y":2}'), ("end_turn", "{}")]  # The clock itself stays healthy here.
    off, off_rows = _real_meter_turn(tmp_path, "off", FailingClock(on=False), calls)
    original = opponents._trace_span

    @opponents.contextmanager
    def corrupt(owner, spans, *args, **kwargs):
        with original(owner, spans, *args, **kwargs):
            yield
        if spans is not None:
            spans.append({"phase": "tool", "value": spans if bad == "self" else bad})

    opponents._trace_span = corrupt
    try:
        out, rows = _real_meter_turn(tmp_path, "bad", FailingClock(), calls)
    finally:
        opponents._trace_span = original
    assert out == off and out["error"] is None
    assert stripped(rows) == stripped(off_rows) and "timing_spans" not in rows[0]
    assert out["dispatched"] == ["events", "look"] and len(rows[0]["tool_results"]) == 2
    assert "object at" not in json.dumps(rows)


def test_transcript_io_failure_is_unchanged_by_capture(tmp_path, monkeypatch):
    """Spans share the existing row write: capture adds no I/O and no new way for it to fail."""
    def run(name, clock):
        target = tmp_path / name
        target.mkdir()  # A directory where the transcript file belongs: every append fails.
        requests = []
        bot = opponents.LLMOpponent("m", client=scripted_client([[("look", '{"x":1,"y":2}'), ("end_turn", "{}")]],
                                                                requests),
                                    player=1, match_id="m", transcript_path=target, meter=Meter(), timing_clock=clock)
        calls = []
        with pytest.raises(OSError) as raised:
            bot.step(NS(state=lambda: {"tick": 1}, _call=lambda cmd, **a: calls.append(cmd) or {"ok": True}))
        return type(raised.value), requests, calls, bot.meter.calls, bot.messages

    import time
    assert run("on", time.monotonic) == run("off", None)


def test_league_resume_and_budget_retry_accept_transcripts_with_timing_spans(tmp_path, monkeypatch):
    from pathlib import Path

    from bridge.referee import Log
    from eval import league
    from eval.verify import read_log

    real = league.verify  # A budget stop exports no episode, as in test_league_failures.py.
    monkeypatch.setattr(league, "verify", lambda path, key: real(path, key) if Path(path).exists()
                        else {"valid": True, "outcome": None})
    stop = {"budget": True}

    def runner(row, path):
        # As run_match: a default-capture LLMOpponent writes the seat's private transcript beside the episode.
        transcript = path.with_suffix(".p1.messages.jsonl")
        transcript.write_text("")
        bot = opponents.LLMOpponent("m", client=scripted_client([[("look", '{"x":1,"y":2}'), ("end_turn", "{}")]], []),
                                    player=1, match_id=row["match_id"], transcript_path=transcript)
        bot.step(NS(state=lambda: {"tick": 1}, _call=lambda cmd, **a: {"ok": True}))
        assert "timing_spans" in json.loads(transcript.read_text().splitlines()[0])
        if stop["budget"] and row["seed"] == 2:
            return {"status": "unfinished", "unfinished_reason": "budget"}, b"fixture"
        log = Log(path, b"fixture")
        outcome = {"winner": 1, "reason": "lord dead"}
        log.write("start", scenario={}, seed=row["seed"], tick=0, scenario_name="fixture", scenario_sha256="fixture")
        log.write("slice", slice=0, tick=1, match_over=outcome, fingerprint="fixture")
        log.write("match_end", tick=1, outcome=outcome)
        log.close()
        return {"status": "finished", "winner": 1}, b"fixture"

    rows = league.schedule(["a", "b"], [1, 2])
    results = league.run_league(rows[:1] + [r for r in rows if r["seed"] == 2][:1], tmp_path, runner)
    first = tmp_path / (rows[0]["match_id"] + ".p1.messages.jsonl")
    kept = first.read_bytes()
    assert [r["status"] for r in read_log(results)] == ["finished", "budget_stopped"]
    stop["budget"] = False
    league.run_league(rows, tmp_path, runner)  # Resume: preflight, budget retry and the rest.
    statuses = {r["match_id"]: r["status"] for r in read_log(results)}
    assert set(statuses) == {r["match_id"] for r in rows} and first.read_bytes() == kept
    assert sum(s == "finished" for s in statuses.values()) == len(rows)
