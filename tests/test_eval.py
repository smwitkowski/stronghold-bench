import hashlib
import hmac
import json

import pytest

from eval.verify import verify
from eval.replay import compare, replay
from eval.ratings import rate, paired_sign_test
from eval.league import schedule, run_league

KEY = b"test"

def signed(rows):
    prev = ""
    result = []
    for i, row in enumerate(rows):
        entry = {"seq": i, "prev": prev, **row}
        entry["mac"] = hmac.new(KEY, json.dumps(entry, sort_keys=True).encode(), hashlib.sha256).hexdigest()
        prev = entry["mac"]
        result.append(entry)
    return result

def episode(fp="abc"):
    return signed([{"kind":"start", "scenario":{}, "seed":1, "tick":0, "scenario_name":"pvp", "scenario_sha256":"hash"},
        {"kind":"submission", "stage":"parse", "player":1, "ok":False},
        {"kind":"submission", "stage":"submit", "player":2, "ok":False},
        {"kind":"command", "stage":"exec", "player":1, "ok":False},
        {"kind":"input", "slice":0, "player":1, "cmd":"end_turn", "args":{"max_ticks":10}},
        {"kind":"input", "slice":0, "player":2, "cmd":"end_turn", "args":{"max_ticks":10}},
        {"kind":"slice", "slice":0, "tick":10, "ticks_run":10, "fingerprint":fp, "match_over":{"winner":1}},
        {"kind":"match_end", "tick":10, "outcome":{"winner":1}}])

def test_chain_and_refusals():
    rows = episode()
    audit = verify(rows, KEY)
    assert audit["valid"]
    assert audit["refusals"] == {"parse":{1:1}, "submit":{2:1}, "exec":{1:1}}
    for field, value in [("mac", "x"), ("seq", 5), ("prev", "x")]:
        rows = episode(); rows[1][field] = value
        assert not verify(rows, KEY)["valid"]

def test_replay():
    assert compare(episode(), episode(), KEY) == "REPLAY-SAME"
    with pytest.raises(ValueError, match="REPLAY-DIFF"):
        compare(episode(), episode("different"), KEY)
    class Player:
        def __init__(self): self.ticks = []
        def end_turn(self, ticks): self.ticks.append(ticks)
    players = {1:Player(), 2:Player()}
    replay(episode(), players, KEY)
    assert players[1].ticks == players[2].ticks == [10]

def test_ratings_and_sign():
    rows = schedule(["a", "b"], range(4))
    for row in rows: row["winner"] = 1 if row["p1"] == "a" else 2
    ratings = rate(rows, anchor="b", resamples=1000)
    assert ratings["players"]["a"]["rating"] > ratings["players"]["b"]["rating"]
    assert paired_sign_test(rows, "a", "b")["p_value"] == .125

def test_league(tmp_path):
    rows = schedule(["a", "b"], [1, 2])
    calls = []
    def runner(row, path):
        calls.append(row["match_id"])
        path.write_text("".join(json.dumps(x) + "\n" for x in episode()))
        return {"winner":1}, KEY
    run_league(rows, tmp_path, runner, jobs=2)
    run_league(rows, tmp_path, runner, jobs=2)
    assert len(calls) == 4


import json
import threading
from http.server import ThreadingHTTPServer
from types import SimpleNamespace
from urllib.error import HTTPError
from urllib.request import Request, urlopen

import pytest

from eval import codex_relay as relay


@pytest.mark.parametrize("status", [401, 403, 429])
def test_upstream_status_and_message_survive_http(monkeypatch, status):
    detail = f"HTTP status {status}: upstream quota or credentials error"
    monkeypatch.setattr(relay.subprocess, "run", lambda *a, **k: SimpleNamespace(
        returncode=1, stderr=detail, stdout=""))
    class Handler(relay.Handler):
        token = "test-token"
    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        request = Request(f"http://127.0.0.1:{server.server_port}/chat/completions",
                          data=b"{}", headers={"Authorization": "Bearer test-token"})
        with pytest.raises(HTTPError) as raised:
            urlopen(request)
        assert raised.value.code == status
        assert json.load(raised.value)["error"] == detail
    finally:
        server.shutdown()
        server.server_close()
        thread.join()


def test_default_league_refuses_unmetered_llm(tmp_path):
    from eval.league import run_match
    with pytest.raises(ValueError, match="meter"):
        run_match({"p1": "llm:example", "p2": "nop"}, tmp_path / "episode.jsonl")


import json

import pytest

from bridge.referee import Log
from eval.replay import compare, replay
from eval.verify import verify

AUDIT_KEY = b"audit-key"


def make_log(path, ai=None, refused=False):
    log = Log(path, AUDIT_KEY)
    log.write("start", scenario={"mvm": {"ai_seat": ai, "slice_ticks": 17}}, seed=3, tick=0, tick_budget=100, scenario_name="test", scenario_sha256="hash")
    if refused:
        log.write("input", player=1, slice=0, cmd="build", args={})
        log.write("submission", player=1, slice=0, cmd="build", stage="parse", ok=False, error="bad")
    for seat in ([1] if ai else [1, 2]):
        log.write("input", player=seat, slice=0, cmd="end_turn", args={})
        log.write("end_turn", player=seat, slice=0, tick=0, max_ticks=17)
    log.write("slice", slice=0, tick=17, ticks_run=17, fingerprint="abc", match_over=None)
    log.close()
    return path


class Player:
    def __init__(self, fail=False):
        self.calls = []
        self.fail = fail

    def _call(self, cmd, **args):
        self.calls.append((cmd, args))
        if cmd == "build" and self.fail:
            raise ValueError("bad")


def test_nested_cpu_and_exact_default(tmp_path):
    path = make_log(tmp_path / "episode", ai=2)
    player = Player()
    replay(path, {1: player}, AUDIT_KEY)
    assert player.calls == [("end_turn", {})]
    assert verify(path, AUDIT_KEY)["valid"]
    assert compare(path, path, AUDIT_KEY) == "REPLAY-SAME"


def test_refusal_must_recur(tmp_path):
    path = make_log(tmp_path / "episode", ai=2, refused=True)
    replay(path, {1: Player(fail=True)}, AUDIT_KEY)
    with pytest.raises(ValueError, match="expected refusal"):
        replay(path, {1: Player()}, AUDIT_KEY)


def test_terminal_slice_requires_end(tmp_path):
    path = tmp_path / "episode"
    log = Log(path, AUDIT_KEY)
    log.write("start", scenario={}, seed=1, tick=0, scenario_name="test", scenario_sha256="hash")
    log.write("slice", slice=0, tick=1, fingerprint="a", match_over={"winner": 1})
    log.close()
    assert not verify(path, AUDIT_KEY)["valid"]


import json
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace

import pytest

from eval.league import BudgetMeter
from env.opponents import LLMOpponent


def test_concurrent_durable_reservations(tmp_path):
    path = tmp_path / "spend.jsonl"
    def attempt(_):
        try:
            BudgetMeter(path, 1, {"m": [1, 1]}).reserve("m", 500000, 0)
            return True
        except ValueError:
            return False
    with ThreadPoolExecutor(max_workers=8) as pool:
        assert sum(pool.map(attempt, range(20))) == 2
    assert len(path.read_text().splitlines()) == 2
    with pytest.raises(ValueError, match="budget"):
        BudgetMeter(path, 1, {"m": [1, 1]}).reserve("m", 1, 1)


def test_malformed_tool_calls_drop_per_call_and_forfeit_after_three(tmp_path):
    meter = BudgetMeter(tmp_path / "spend.jsonl", 1, {"m": [1, 1]})
    executed = []
    class Completions:
        def __init__(self): self.requests = []
        def create(self, **kwargs):
            self.requests.append(kwargs)
            if len(self.requests) == 1:
                # Mixed turn: 1 valid + 1 malformed -> valid executes, malformed gets parse feedback, 0 retries
                calls = [
                    SimpleNamespace(id="c1", function=SimpleNamespace(name="set_tax", arguments='{"level": 0}')),
                    SimpleNamespace(id="c2", function=SimpleNamespace(name="build", arguments="{bad")),
                ]
            else:
                calls = [SimpleNamespace(id=f"b{len(self.requests)}", function=SimpleNamespace(name="x", arguments="bad"))]
            return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=None, tool_calls=calls))])
    completions = Completions()
    client = SimpleNamespace(chat=SimpleNamespace(completions=completions))
    game = SimpleNamespace(state=lambda: {}, _call=lambda name, **kw: executed.append((name, kw)) or {"ok": True})
    bot = LLMOpponent("m", client=client, meter=meter)
    # Turn 1: mixed valid + malformed -> 1 request, valid call ran, consecutive_malformed stays 0
    bot.step(game)
    assert len(completions.requests) == 1
    assert executed == [("set_tax", {"level": 0})]
    assert bot.parse_refusals == 1 and bot.consecutive_malformed == 0
    # Turns 2 & 3: all-malformed -> do not raise yet (0 retries per turn)
    bot.step(game)
    bot.step(game)
    assert len(completions.requests) == 3 and bot.consecutive_malformed == 2
    # Turn 4: 3rd consecutive all-malformed turn -> forfeits
    with pytest.raises(ValueError, match="forfeit: 3 consecutive malformed"):
        bot.step(game)
    assert len(completions.requests) == 4
    assert all(r["max_completion_tokens"] == 1024 for r in completions.requests)
    assert len((tmp_path / "spend.jsonl").read_text().splitlines()) == 4


def test_budget_and_missing_price_stop_before_request(tmp_path):
    class Completions:
        def create(self, **kwargs): pytest.fail("request dispatched")
    client = SimpleNamespace(chat=SimpleNamespace(completions=Completions()))
    game = SimpleNamespace(state=lambda: {})
    for prices, budget in (({}, 1), ({"m": [1, 1]}, 0)):
        meter = BudgetMeter(tmp_path / "spend.jsonl", budget, prices)
        with pytest.raises(ValueError):
            LLMOpponent("m", client=client, meter=meter).step(game)


def test_league_rejects_result_disagreeing_with_signed_log(tmp_path):
    def runner(row, path):
        path.write_text("".join(json.dumps(x) + "\n" for x in episode()))
        return {"winner": 2}, KEY
    with pytest.raises(ValueError, match="disagrees"):
        run_league(schedule(["a", "b"], [1])[:1], tmp_path, runner)


import hashlib
import hmac
import json

import pytest

from eval.replay import replay_verified


def replay_episode(key, fingerprint="abc", tick=10, winner=None):
    rows = [
        {"kind": "start", "scenario": {"mvm": {"ai_seat": 2}}, "scenario_name": "cpu", "seed": 3, "tick": 0, "scenario_sha256": "hash"},
        {"kind": "input", "slice": 0, "player": 1, "cmd": "end_turn", "args": {}},
        {"kind": "slice", "slice": 0, "tick": tick, "ticks_run": 10, "fingerprint": fingerprint, "match_over": winner},
    ]
    if winner is not None:
        rows.append({"kind": "match_end", "outcome": winner})
    result, prev = [], ""
    for seq, row in enumerate(rows):
        entry = {"seq": seq, "prev": prev, **row}
        entry["mac"] = hmac.new(key, json.dumps(entry, sort_keys=True).encode(), hashlib.sha256).hexdigest()
        result.append(entry)
        prev = entry["mac"]
    return result


@pytest.mark.parametrize("change", [{}, {"fingerprint": "other"}, {"tick": 11}, {"winner": {"winner": 1}}])
def test_verified_replay(change):
    original_key, fresh_key = b"original", b"fresh"
    calls = []
    class Player:
        def _call(self, command, **kwargs): calls.append((command, kwargs))
        def close(self): calls.append("closed")
    class Container:
        log_key = fresh_key
        def __init__(self, scenario, seed): calls.append((scenario, seed))
        def __enter__(self): return self
        def __exit__(self, *args): calls.append("container closed")
        def client(self, seat):
            assert seat == 1
            return Player()
        def logs(self, destination):
            from pathlib import Path
            (Path(destination) / "episode-test.jsonl").write_text("".join(json.dumps(row) + "\n" for row in replay_episode(fresh_key, **change)))
    if change:
        with pytest.raises(ValueError, match="REPLAY-DIFF"):
            replay_verified(replay_episode(original_key), original_key, container_factory=Container)
    else:
        assert replay_verified(replay_episode(original_key), original_key, container_factory=Container) == "REPLAY-SAME"
    assert calls == [("cpu", 3), ("end_turn", {}), "closed", "container closed"]
