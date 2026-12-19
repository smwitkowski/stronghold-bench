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
        def health(self): return {"ok": True}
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

    def health(self):
        return {"ok": True}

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
    game = SimpleNamespace(
        state=lambda: {},
        _call=lambda name, **kw: [] if name == "events" else (executed.append((name, kw)) or {"ok": True}),
    )
    bot = LLMOpponent("m", client=client, meter=meter, max_requests=1)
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
    assert all(r["max_completion_tokens"] == 12288 for r in completions.requests)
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
        def health(self): return {"ok": True}
        def close(self): calls.append("closed")
    class Container:
        log_key = fresh_key
        def __init__(self, scenario, seed, flush_order, admission): calls.append((scenario, seed, flush_order, admission))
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
    assert calls == [("cpu", 3, "arrival", "arrival"), ("end_turn", {}), "closed", "container closed"]


def _make_call(call_id, name, args):
    return SimpleNamespace(id=call_id, function=SimpleNamespace(name=name, arguments=json.dumps(args)))


def _scripted_client(script):
    requests = []
    idx = 0
    class Completions:
        def create(self, **kwargs):
            nonlocal idx
            # Snapshot messages at request time so later mutations don't obscure history
            requests.append({**kwargs, "messages": list(kwargs["messages"])})
            calls = script[idx] if idx < len(script) else []
            idx += 1
            return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=None, tool_calls=calls))])
    return SimpleNamespace(chat=SimpleNamespace(completions=Completions())), requests


def test_llm_multistep_read_then_act_stops_on_end_turn():
    script = [
        [_make_call("c1", "find_sites", {"building": "mercenary_post", "limit": 1})],
        [
            _make_call("c2", "build", {"building": "mercenary_post", "x": 12, "y": 34}),
            _make_call("c3", "end_turn", {}),
        ],
        [_make_call("c4", "set_tax", {"level": 5})],  # must not be reached
    ]
    client, requests = _scripted_client(script)
    executed = []
    def _call(name, **kw):
        if name == "events":
            return [{"seq": 3, "kind": "spawn"}]
        executed.append((name, kw))
        if name == "find_sites":
            return [{"x": 12, "y": 34}]
        return {"ok": True}
    game = SimpleNamespace(state=lambda: {"gold": 500}, _call=_call)
    bot = LLMOpponent("m", player=1, client=client, max_requests=6)
    bot.step(game)

    assert len(requests) == 2
    assert executed == [
        ("find_sites", {"building": "mercenary_post", "limit": 1}),
        ("build", {"building": "mercenary_post", "x": 12, "y": 34}),
    ]
    assert bot._last_event_seq == 3
    assert requests[0]["messages"][0]["role"] == "system"
    assert "Player 1" in requests[0]["messages"][0]["content"]


def test_llm_stops_at_max_requests_without_end_turn():
    script = [[_make_call(f"c{i}", "find_sites", {"building": "woodcutter"})] for i in range(10)]
    client, requests = _scripted_client(script)
    game = SimpleNamespace(state=lambda: {}, _call=lambda name, **kw: [] if name == "events" else [{"x": 1, "y": 2}])
    bot = LLMOpponent("m", client=client, max_requests=3)
    bot.step(game)
    assert len(requests) == 3

    with pytest.raises(ValueError, match="max_requests"):
        LLMOpponent("m", client=client, max_requests=0)


def test_llm_note_tool_persists_across_turns():
    long_note = "enemy at (200, 150); " + ("x" * 1200)
    script = [
        [_make_call("n1", "note", {"text": long_note}), _make_call("e1", "end_turn", {})],
        [],
    ]
    client, requests = _scripted_client(script)
    game_calls = []
    game = SimpleNamespace(
        state=lambda: {"gold": 100},
        _call=lambda name, **kw: [] if name == "events" else game_calls.append((name, kw)),
    )
    bot = LLMOpponent("m", client=client)
    bot.step(game)
    assert game_calls == []  # note and end_turn are handled client-side
    assert len(bot.note) == 1000
    assert bot.note.startswith("enemy at (200, 150); ")

    bot.step(game)
    turn2_user = json.loads(requests[1]["messages"][-1]["content"])
    assert turn2_user["note"] == bot.note


def test_llm_resolved_surfaces_last_turn_results():
    script = [[_make_call("e1", "end_turn", {})], [_make_call("e2", "end_turn", {})]]
    client, requests = _scripted_client(script)
    game = SimpleNamespace(state=lambda: {"tick": 10}, _call=lambda name, **kw: [])
    bot = LLMOpponent("m", client=client)
    bot.step(game)
    turn1_obs = json.loads(requests[0]["messages"][-1]["content"])
    assert "last_turn_results" not in turn1_obs

    bot.resolved({"results": [{"ok": True, "cmd": "build"}, {"ok": False, "error": "no gold"}]})
    bot.step(game)
    turn2_obs = json.loads(requests[1]["messages"][-1]["content"])
    assert turn2_obs["last_turn_results"] == [{"ok": True, "cmd": "build"}, {"ok": False, "error": "no gold"}]


def test_llm_trimming_preserves_system_message_at_index_0():
    script = [
        [_make_call("c1", "set_tax", {"level": 0}), _make_call("e1", "end_turn", {})],
        [_make_call("c2", "set_tax", {"level": 1}), _make_call("e2", "end_turn", {})],
        [_make_call("c3", "set_tax", {"level": 2}), _make_call("e3", "end_turn", {})],
    ]
    client, requests = _scripted_client(script)
    game = SimpleNamespace(state=lambda: {}, _call=lambda name, **kw: [] if name == "events" else {"ok": True})
    bot = LLMOpponent("m", client=client, max_messages=4, system_prompt="SYS")
    for _ in range(3):
        bot.step(game)

    # Every request keeps system prompt at index 0 and never starts body with a tool message
    for req in requests:
        msgs = req["messages"]
        assert msgs[0] == {"role": "system", "content": "SYS"}
        assert msgs[1]["role"] == "user"
    assert bot.messages[0] == {"role": "system", "content": "SYS"}


def test_cpu_ladder_defaults_to_three_map_tiers():
    from eval.cpu_ladder import schedule

    rows = schedule(["rush"], [1])
    assert [row["scenario"] for row in rows] == [
        "cpu-rat",
        "cpu-saladin-arnon",
        "cpu-wolf-height",
    ]
    assert [row["match_id"] for row in rows] == [
        f'rush-vs-{row["scenario"]}-s1' for row in rows
    ]


def test_cpu_ladder_cli_passes_budget_and_prices_for_llm(monkeypatch, tmp_path):
    from eval import cpu_ladder, league

    captured = {}

    def fake_run_league(rows, output, runner, *, jobs=1, budget=25, prices=None, max_output_tokens=4096, **_):
        captured.update(rows=rows, output=output, runner=runner, jobs=jobs, budget=budget, prices=prices, max_output_tokens=max_output_tokens)

    monkeypatch.setattr(league, "run_league", fake_run_league)
    out = str(tmp_path / "out")
    prices = {"openai/gpt-4o-mini": [0.15, 0.6]}
    cpu_ladder.main([
        "--players", "llm:openai/gpt-4o-mini",
        "--seeds", "1",
        "--lords", "rat", "snake",
        "--run",
        "--output", out,
        "--jobs", "2",
        "--budget", "5.5",
        "--prices", json.dumps(prices),
        "--max-output-tokens", "2222",
    ])
    assert captured["max_output_tokens"] == 2222
    assert captured["output"] == out
    assert captured["runner"] is league.run_match
    assert captured["jobs"] == 2
    assert captured["budget"] == 5.5
    assert captured["prices"] == prices
    assert [(r["p1"], r["p2"], r["scenario"], r["seed"]) for r in captured["rows"]] == [
        ("llm:openai/gpt-4o-mini", "cpu", "cpu-rat", 1),
        ("llm:openai/gpt-4o-mini", "cpu", "cpu-snake", 1),
    ]

    with pytest.raises(SystemExit):
        cpu_ladder.main(["--players", "llm:openai/gpt-4o-mini", "--run"])


def test_llm_reserves_actual_input_bound_and_records_actual_usage(tmp_path):
    from decimal import Decimal

    meter = BudgetMeter(tmp_path / "spend.jsonl", 5, {"m": [2, 10]})
    usages = [
        SimpleNamespace(prompt_tokens=1500, completion_tokens=200),
        SimpleNamespace(prompt_tokens=2000, completion_tokens=100, model_extra={"cost": 0.0123}),
        SimpleNamespace(prompt_tokens=38, completion_tokens=25, model_extra={
            "cost": 0,
            "is_byok": True,
            "cost_details": {"upstream_inference_cost": 0.0002445},
        }),
    ]
    idx = 0

    class Completions:
        def create(self, **kwargs):
            nonlocal idx
            usage = usages[idx]
            idx += 1
            return SimpleNamespace(
                id=f"gen-{idx}",
                choices=[SimpleNamespace(message=SimpleNamespace(content=None, tool_calls=[_make_call(f"e{idx}", "end_turn", {})]))],
                usage=usage,
            )

    client = SimpleNamespace(chat=SimpleNamespace(completions=Completions()))
    game = SimpleNamespace(state=lambda: {"gold": 250}, _call=lambda name, **kw: [])
    bot = LLMOpponent("m", client=client, meter=meter, max_input_tokens=131072, max_output_tokens=1024)
    bot.step(game)
    bot.step(game)
    bot.step(game)

    spend_rows = [json.loads(line) for line in (tmp_path / "spend.jsonl").read_text().splitlines()]
    reservations = [row for row in spend_rows if "input_tokens" in row]
    assert len(reservations) == 3
    for row in reservations:
        assert 0 < row["input_tokens"] < 131072
        assert row["output_tokens"] == 1024

    assert bot.request_count == 3
    assert bot.actual_prompt_tokens == 3538
    assert bot.actual_completion_tokens == 325
    # Use reported costs when available, and estimate missing or BYOK costs.
    expected_cost = Decimal("0.005") + Decimal("0.0123") + Decimal("0.000326")
    assert meter.actual_cost == expected_cost
    assert bot.actual_cost == pytest.approx(float(expected_cost))

    usage_rows = [json.loads(line) for line in (tmp_path / "usage.jsonl").read_text().splitlines()]
    assert len(usage_rows) == 3
    assert usage_rows[0]["kind"] == "actual"
    assert usage_rows[0]["prompt_tokens"] == 1500
    assert usage_rows[0]["completion_tokens"] == 200
    assert Decimal(usage_rows[0]["charge"]) == Decimal("0.005")
    assert usage_rows[1]["kind"] == "actual"
    assert Decimal(usage_rows[1]["charge"]) == Decimal("0.0123")
    assert usage_rows[1]["provider_cost"] == "0.0123"
    assert Decimal(usage_rows[2]["charge"]) == Decimal("0.000326")
    assert usage_rows[2]["provider_cost"] == "0"
    assert usage_rows[2]["is_byok"] is True
    assert usage_rows[2]["upstream_inference_cost"] == "0.0002445"
    assert usage_rows[2]["generation_id"] == "gen-3"


@pytest.mark.parametrize("bad_timeout", [0, -1, -0.5, float("nan"), float("inf")])
def test_llm_rejects_non_positive_timeout(bad_timeout):
    client = SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace()))
    with pytest.raises(ValueError, match="timeout"):
        LLMOpponent("m", client=client, timeout=bad_timeout)


def test_league_accepts_unfinished_open_log(tmp_path):
    open_log = signed([
        {"kind": "start", "scenario": {"cap_rule": "lord_death", "tick_budget": None}, "seed": 1, "tick": 0, "scenario_name": "pvp-ltn-lord-death", "scenario_sha256": "hash"},
        {"kind": "input", "slice": 0, "player": 1, "cmd": "end_turn", "args": {"max_ticks": 10}},
        {"kind": "input", "slice": 0, "player": 2, "cmd": "end_turn", "args": {"max_ticks": 10}},
        {"kind": "slice", "slice": 0, "tick": 10, "ticks_run": 10, "fingerprint": "abc", "match_over": None},
    ])
    rows = schedule(["a", "b"], [1])[:1]

    def runner(row, path):
        path.write_text("".join(json.dumps(x) + "\n" for x in open_log), encoding="utf-8")
        return {
            "status": "unfinished",
            "unfinished_reason": "wall_clock",
            "winner": None,
            "outcome": None,
        }, KEY

    results_path = run_league(rows, tmp_path, runner)
    written = [json.loads(line) for line in results_path.read_text(encoding="utf-8").splitlines()]
    assert len(written) == 1
    assert written[0]["status"] == "unfinished"
    assert written[0]["unfinished_reason"] == "wall_clock"
    assert written[0]["winner"] is None
    assert written[0]["outcome"] is None

    # A closed log claiming unfinished should still be rejected
    bad_dir = tmp_path / "bad"
    def bad_runner(row, path):
        path.write_text("".join(json.dumps(x) + "\n" for x in episode()), encoding="utf-8")
        return {"status": "unfinished", "unfinished_reason": "wall_clock", "winner": None, "outcome": None}, KEY

    with pytest.raises(ValueError, match="invalid, failed or incomplete match log"):
        run_league(rows, bad_dir, bad_runner)


def test_ratings_exclude_unfinished_rows():
    finished = schedule(["a", "b"], [1])
    for row in finished:
        row["status"] = "finished"
        row["winner"] = 1 if row["p1"] == "a" else 2
    unfinished = schedule(["a", "b"], [2])
    for row in unfinished:
        row["status"] = "unfinished"
        row["unfinished_reason"] = "budget"
        row["winner"] = None
        row["outcome"] = None

    ratings = rate(finished + unfinished, anchor="b", resamples=1000)
    assert ratings["unfinished"] == 2
    assert ratings["errors"] == 0
    assert ratings["players"]["a"]["games"] == 2
    assert ratings["players"]["a"]["wins"] == 2
    assert ratings["players"]["a"]["draws"] == 0
    assert ratings["players"]["b"]["games"] == 2
    assert ratings["players"]["b"]["losses"] == 2
    assert ratings["players"]["b"]["draws"] == 0

    sign = paired_sign_test(finished + unfinished, "a", "b")
    assert sign["positive"] == 1
    assert sign["negative"] == 0
    assert sign["ties"] == 0


def test_paired_sign_test_cannot_match_opposite_seats_across_cutoff_seeds():
    rows = schedule(["a", "b"], [1, 2])
    finished_p1 = {1: "a", 2: "b"}
    for row in rows:
        if row["p1"] == finished_p1[row["seed"]]:
            row.update(status="finished", winner=1 if row["p1"] == "a" else 2)
        else:
            row.update(status="unfinished", unfinished_reason="wall_clock", winner=None)

    # Player a won in both seats, but neither seed has a finished reverse game.
    assert paired_sign_test(rows, "a", "b") == {
        "positive": 0, "negative": 0, "ties": 0, "p_value": 1.0,
    }
    complete = schedule(["a", "b"], [3])
    for row in complete:
        row.update(status="finished", winner=1 if row["p1"] == "b" else 2)
    assert paired_sign_test(rows + complete, "a", "b") == {
        "positive": 0, "negative": 1, "ties": 0, "p_value": 1.0,
    }


def test_llm_prompt_caching_breakpoints_and_cached_tokens(tmp_path):
    from types import SimpleNamespace
    from env.opponents import LLMOpponent
    from eval.league import BudgetMeter

    sent = []

    class FakeCompletions:
        def __init__(self):
            self.n = 0

        def create(self, **kwargs):
            sent.append((kwargs["messages"], kwargs["tools"]))
            self.n += 1
            usage = SimpleNamespace(
                prompt_tokens=2000,
                completion_tokens=40,
                cost=0.001,
                prompt_tokens_details=SimpleNamespace(cached_tokens=1500 if self.n > 1 else 0),
                model_extra={},
            )
            if self.n == 1:
                call = SimpleNamespace(id="c1", function=SimpleNamespace(name="note", arguments='{"text": "plan"}'))
                return SimpleNamespace(id="g1", choices=[SimpleNamespace(message=SimpleNamespace(content=None, tool_calls=[call]))], usage=usage)
            call = SimpleNamespace(id="c2", function=SimpleNamespace(name="end_turn", arguments="{}"))
            return SimpleNamespace(id="g2", choices=[SimpleNamespace(message=SimpleNamespace(content=None, tool_calls=[call]))], usage=usage)

    client = SimpleNamespace(chat=SimpleNamespace(completions=FakeCompletions()))
    meter = BudgetMeter(tmp_path / "spend.jsonl", 10, {"anthropic/claude-sonnet-5.5": [2.0, 10.0]})
    bot = LLMOpponent("anthropic/claude-sonnet-5.5", player=1, client=client, meter=meter)
    game = SimpleNamespace(state=lambda: {"tick": 0, "gold": 100})
    bot.step(game)

    assert len(sent) == 2
    # Request 1: system prompt + last tool get ephemeral cache_control; self.messages stays plain str
    m1, t1 = sent[0]
    assert t1[-1]["cache_control"] == {"type": "ephemeral"}
    assert m1[0]["content"][0]["cache_control"] == {"type": "ephemeral"}
    assert isinstance(bot.messages[0]["content"], str)
    # Request 2: rolling prefix user message also gets cache_control
    m2, _ = sent[1]
    assert any(
        isinstance(m.get("content"), list) and m["content"][0].get("cache_control") == {"type": "ephemeral"}
        for m in m2[1:-1]
    )
    assert bot.actual_cached_tokens == 1500
    usage_rows = [json.loads(l) for l in (tmp_path / "usage.jsonl").read_text(encoding="utf-8").splitlines()]
    assert usage_rows[-1]["cached_tokens"] == 1500

    # Non-Anthropic/Gemini models (e.g. codex/gpt-6.1-sol) and prompt_caching=False do not inject cache_control
    sent.clear()
    bot_codex = LLMOpponent("codex/gpt-6.1-sol", player=1, client=SimpleNamespace(chat=SimpleNamespace(completions=FakeCompletions())))
    bot_codex.step(game)
    mc, tc = sent[0]
    assert "cache_control" not in tc[-1]
    assert isinstance(mc[0]["content"], str)

    sent.clear()
    bot_off = LLMOpponent("anthropic/claude-sonnet-5.5", player=1, client=SimpleNamespace(chat=SimpleNamespace(completions=FakeCompletions())), prompt_caching=False)
    bot_off.step(game)
    mo, to = sent[0]
    assert "cache_control" not in to[-1]
    assert isinstance(mo[0]["content"], str)


def test_llm_batch_trimming_keeps_stable_prefix_until_high_watermark():
    script = [[_make_call(f"e{i}", "end_turn", {})] for i in range(5)]
    client, requests = _scripted_client(script)
    game = SimpleNamespace(state=lambda: {"tick": 1}, _call=lambda name, **kw: [] if name == "events" else {"ok": True})
    # High watermark 11, low watermark 5: turns 1..3 grow without trimming, turn 4 triggers batch trim to <=5.
    bot = LLMOpponent("m", client=client, max_messages=11, trim_to_messages=5, system_prompt="SYS")
    for _ in range(4):
        bot.step(game)

    lengths = [len(req["messages"]) for req in requests]
    # Turn 1: [sys, u1] = 2; Turn 2: [sys, u1, a1, t1, u2] = 5; Turn 3: 8; Turn 4: 11 (still <=11, no trim)
    assert lengths == [2, 5, 8, 11]
    # Turn 5 pushes to 14 > 11, batch-trims down to <=5 (system + latest user turn)
    bot.step(game)
    assert len(requests[4]["messages"]) <= 5
    assert requests[4]["messages"][0] == {"role": "system", "content": "SYS"}
    assert requests[4]["messages"][1]["role"] == "user"


def test_cpu_ladder_max_seconds_forwarded_only_when_set(monkeypatch, tmp_path):
    from eval import cpu_ladder, league

    calls = []
    monkeypatch.setattr(league, "run_league", lambda rows, output, runner, **kw: calls.append(kw))
    base = ["--players", "rush", "--seeds", "1", "--run", "--output", str(tmp_path)]
    cpu_ladder.main(base)
    cpu_ladder.main(base + ["--max-seconds", "30"])
    assert "max_seconds" not in calls[0]
    assert calls[1]["max_seconds"] == 30.0


def test_league_budget_stopped_rerun_on_resume(tmp_path):
    open_log = signed([
        {"kind": "start", "scenario": {"cap_rule": "lord_death", "tick_budget": None}, "seed": 1, "tick": 0, "scenario_name": "pvp-ltn-lord-death", "scenario_sha256": "hash"},
        {"kind": "input", "slice": 0, "player": 1, "cmd": "end_turn", "args": {"max_ticks": 10}},
        {"kind": "input", "slice": 0, "player": 2, "cmd": "end_turn", "args": {"max_ticks": 10}},
        {"kind": "slice", "slice": 0, "tick": 10, "ticks_run": 10, "fingerprint": "abc", "match_over": None},
    ])
    rows = schedule(["a", "b"], [1])[:1]
    calls = []

    def runner(row, path):
        calls.append(row["match_id"])
        path.write_text("".join(json.dumps(x) + "\n" for x in open_log), encoding="utf-8")
        return {"status": "unfinished", "unfinished_reason": "budget", "winner": None, "outcome": None}, KEY

    results = run_league(rows, tmp_path, runner)
    assert json.loads(results.read_text().splitlines()[0])["status"] == "budget_stopped"
    run_league(rows, tmp_path, runner)
    assert len(calls) == 2


def test_ratings_unfinished_as_draws_option():
    finished = schedule(["a", "b"], [1])
    for row in finished:
        row["status"] = "finished"
        row["winner"] = 1 if row["p1"] == "a" else 2
    stopped = schedule(["a", "b"], [2]) + schedule(["a", "b"], [3])
    for i, row in enumerate(stopped):
        row["status"] = "unfinished" if i < 2 else "budget_stopped"
        row["unfinished_reason"] = "wall_clock" if i < 2 else "budget"
        row["winner"] = None
    rows = finished + stopped
    default = rate(rows, anchor="b", resamples=1000)
    assert default["unfinished"] == 4
    assert default["players"]["a"]["draws"] == 0
    opt = rate(rows, anchor="b", resamples=1000, unfinished_as_draws=True)
    assert opt["unfinished"] == 2
    assert opt["players"]["a"]["draws"] == 2
    assert opt["players"]["a"]["wins"] == 2


@pytest.mark.parametrize("count", [100, 101])
def test_react_renders_each_unit_once_for_auto_state_and_camera_reads(count):
    from bridge.view import redact_state

    own = [dict(id=i, type="archer", owner=1, x=1, y=1) for i in range(50)]
    live = [dict(id=i, type=22, owner=2, x=5, y=5, hp=100) for i in range(50, count)]
    camera = SimpleNamespace(contains=lambda x, y: True, info=lambda: {})
    state = redact_state({"units": own}, 1, camera, live, [], {22: "archer"}, set())
    original = json.dumps(state)
    client, requests = _scripted_client([
        [_make_call("s", "state", {}), _make_call("l", "look", {"x": 5, "y": 5})],
        [_make_call("e", "end_turn", {})],
    ])
    game = SimpleNamespace(state=lambda: state, _call=lambda cmd, **kw: [] if cmd == "events" else state)
    LLMOpponent("test", player=1, client=client).step(game)
    messages = requests[-1]["messages"]
    auto = json.loads(next(m["content"] for m in messages if m["role"] == "user"))["state"]
    reads = [json.loads(m["content"]) for m in messages if m["role"] == "tool"]
    assert len(reads) == 2
    for view in [auto, *reads]:
        assert "units" not in view and "unit_groups" not in view
        assert view["enemy"] == {"buildings": []}
        assert [u["id"] for u in view["own_units"] + view["enemy_units"]] == list(range(count))
    assert json.dumps(state) == original
