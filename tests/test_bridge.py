"""Offline checks for paused-turn game primitives."""
from dataclasses import FrozenInstanceError

import pytest

from bridge.game import EffectBuffer, Game, ReservationOverlay, TurnSnapshot


def test_effect_buffer_flushes_in_submission_order():
    effects = EffectBuffer()
    seen = []
    effects.append(seen.append, "queue")
    effects.append(seen.append, "write")
    assert seen == []
    effects.flush()
    assert seen == ["queue", "write"]
    effects.flush()
    assert seen == ["queue", "write"]


def test_partial_buy_settles_each_receipt_in_queue_order(monkeypatch):
    game = Game.__new__(Game)
    game.pid = 123
    game._mvm_paused = True
    game._pending, game._pending_demolish, game._pending_walls = [], [], []
    game._buildings_snapshot, game._toggle_overlay = [], {}
    game._snapshot_stock = lambda: None
    events = []
    game._emit = lambda kind, **data: events.append((kind, data))
    first, second = {}, {}
    game._mvm_trade_pending = [dict(direction=0, player=1, resource=1, good="wood", qty=10,
                                    lots=2, receipt=r) for r in (first, second)]
    counters = {(0, 33): 17}
    monkeypatch.setattr("bridge.game.trade_counters", lambda pid: [{33: counters[0, 33]}, {}, {}])
    game.effect_buffer = EffectBuffer()
    game.effect_buffer.append(counters.update, {(0, 33): 20})  # three of four lots filled
    game.flush_deferred_effects()
    game._resolve_pending()
    assert first == {"completed": 2, "lots": 2}
    assert second["completed"] == 1 and second["lots"] == 2 and second["error"]
    assert [kind for kind, _ in events] == ["trade_refused"]
    assert not game._mvm_trade_pending


def test_snapshot_is_frozen_and_reservations_are_separate():
    snapshot = TurnSnapshot({}, {}, {}, {}, None, (), (), ())
    with pytest.raises(FrozenInstanceError):
        snapshot.terrain = None
    one, two = ReservationOverlay(), ReservationOverlay()
    one.resources[1] = {"gold": 10}
    assert two.resources == {}


def test_stock_reservation_prevents_overspend():
    game = Game.__new__(Game)
    game.realtime = False
    game._stock_snapshot = {1: {"gold": 100}}
    game.reservations = ReservationOverlay()
    game._reserved = game.reservations.resources
    game._reserve_stock(1, gold=60)
    assert game._available_stock(1)["gold"] == 40


def test_invalid_farm_site_is_refused_before_queue(monkeypatch):
    from bridge.errors import GameError
    game = Game.__new__(Game)
    game.finished = False
    game.rt_runout = False
    game.game_over = None
    game.decorations = {}
    game.level = 5
    game.building_names = ["wheat_farm"]
    game._mvm_paused = True
    monkeypatch.setattr(game, "_check_budget", lambda: None)
    monkeypatch.setattr(game, "_taken", lambda *args: set())
    class Terrain:
        def site_error(self, *args):
            return "not farmable"
    monkeypatch.setattr(game, "_check_terrain", lambda: Terrain())
    with pytest.raises(GameError, match="not farmable"):
        game.build("wheat_farm", 10, 10)


"""Offline contract tests for the referee and its HTTP transport."""
import hashlib
import hmac
import json
from concurrent.futures import ThreadPoolExecutor

import pytest
from starlette.testclient import TestClient

from bridge.errors import GameError
from bridge.referee import MatchReferee, decide
from bridge.server import create_app, reset_token


class FakeGame:
    def __init__(self):
        self.tick = 0
        self.budget = 1000
        self.events = []
        self.keeps = {1: (10, 10), 2: (90, 90)}
        self.flushed = 0
        self.attacks = []

    def state(self, *, player):
        return {"player": player, "tick": self.tick}

    def match_result(self):
        return None

    def flush_deferred_effects(self):
        self.flushed += 1

    def advance_observed(self, ticks, observe):
        for _ in range(ticks):
            self.tick += 1
            if observe():
                break

    def attack(self, unit_ids, target_id, *, player):
        if target_id == 99:
            raise GameError("off-camera target")
        self.attacks.append((player, unit_ids, target_id))
        return {"accepted": True}

    def build(self, building, x, y, *, player):
        return {"accepted": True}


@pytest.fixture
def match(tmp_path):
    game = FakeGame()
    ref = MatchReferee(game, {"slice_ticks": 10, "alert_min_ticks": 5}, 1, b"secret", tmp_path)
    yield ref
    ref.log.close()


def entries(ref):
    return [json.loads(line) for line in ref.log.path.read_text().splitlines()]


def test_lockstep_waits_for_both_players(match):
    with ThreadPoolExecutor(max_workers=1) as pool:
        first = pool.submit(match.call, 1, "end_turn", {})
        with match.condition:
            assert match.condition.wait_for(lambda: 1 in match.ready, timeout=1) or 1 in match.ready
        assert match.game.tick == 0
        second = match.call(2, "end_turn", {"max_ticks": 7})
        result = first.result(timeout=1)
    assert result["ticks_run"] == second["ticks_run"] == 7
    assert match.game.flushed == 1
    assert match.slice == 1


def test_ai_seat_auto_ready_and_rejects_human_ai_calls(tmp_path):
    ref = MatchReferee(FakeGame(), {"ai_seat": 2, "slice_ticks": 10}, 1, b"secret", tmp_path)
    try:
        with pytest.raises(GameError):
            ref.call(2, "state", {})
        assert ref.call(1, "end_turn", {})["ticks_run"] == 10
        assert ref.ready == {2}
    finally:
        ref.log.close()


def test_hmac_chain_and_submission_stages(match):
    with pytest.raises(GameError):
        match.call(1, "attack", {"unit_ids": "bad", "target_id": 1})
    with pytest.raises(GameError):
        match.call(1, "attack", {"unit_ids": [1], "target_id": 99})
    match.call(1, "attack", {"unit_ids": [1], "target_id": 2})
    rows = entries(match)
    prev = ""
    for seq, row in enumerate(rows):
        mac = row.pop("mac")
        assert row["seq"] == seq and row["prev"] == prev
        assert hmac.compare_digest(mac, hmac.new(b"secret", json.dumps(row, sort_keys=True).encode(), hashlib.sha256).hexdigest())
        prev = mac
    assert [(r["kind"], r.get("stage"), r.get("ok")) for r in rows if r["kind"] in {"submission", "command"}] == [
        ("submission", "parse", False), ("submission", "submit", False),
        ("submission", "submit", True)]


def test_peace_is_immediate(tmp_path):
    ref = MatchReferee(FakeGame(), {"ai_seat": 2, "peace_ticks": 20}, 1, b"secret", tmp_path)
    try:
        with pytest.raises(GameError, match="peace"):
            ref.call(1, "attack", {"unit_ids": [1], "target_id": 2})
    finally:
        ref.log.close()


def test_execution_is_logged_after_effects_are_flushed(match):
    match.call(1, "attack", {"unit_ids": [1], "target_id": 2})
    assert not [row for row in entries(match) if row["kind"] == "command" and row.get("stage") == "exec"]
    with ThreadPoolExecutor(max_workers=1) as pool:
        first = pool.submit(match.call, 1, "end_turn", {})
        match.call(2, "end_turn", {})
        first.result(timeout=1)
    assert [row for row in entries(match) if row["kind"] == "command" and row.get("stage") == "exec"]


def test_referee_disables_pvp_ai_but_preserves_cpu(monkeypatch, tmp_path):
    import bridge.memory as memory
    import bridge.view as view
    game = FakeGame()
    game.pid, game.bt_names = 42, {}
    writes = []
    monkeypatch.setattr(memory, "ui_write", lambda addr, value, *, pid: writes.append((addr, value, pid)))
    monkeypatch.setattr(memory, "Terrain", lambda pid: object())
    monkeypatch.setattr(memory, "buildings", lambda *args: [
        {"owner": 1, "type": "keep", "x": 10, "y": 10},
        {"owner": 2, "type": "keep", "x": 90, "y": 90}])
    monkeypatch.setattr(memory, "i32", lambda *args: 1)
    monkeypatch.setattr(view.Camera, "from_game", lambda *args: object())
    ref = MatchReferee(game, {}, 1, b"test", tmp_path)
    assert writes == [(0x0191DE7C + 8, 0, 42), (0x0115BDF8 + 2 * memory.STRIDE + 0x2300, 0, 42),
                      (0x0191DE10 + 8, 2, 42)]
    ref.log.close()
    writes.clear()
    ref = MatchReferee(game, {"ai_seat": 2}, 1, b"test", tmp_path)
    assert not writes
    ref.log.close()


def test_start_log_has_scenario_provenance_and_pins(tmp_path):
    game = FakeGame()
    game.pins = lambda: {"exe_sha256": "exe", "save_sha256": "save"}
    scenario = {"scenario_name": "pvp", "scenario_sha256": "abc"}
    ref = MatchReferee(game, scenario, 3, b"test", tmp_path)
    row = entries(ref)[0]
    assert (row["scenario_name"], row["scenario_sha256"], row["tick_budget"]) == ("pvp", "abc", 1000)
    assert (row["exe_sha256"], row["save_sha256"]) == ("exe", "save")
    ref.log.close()


def test_find_sites_uses_home_half_and_default_keep(match):
    def sites(building, limit=5, near=None, player=1, region=None, probe_limit="legacy"):
        return {"near": near, "region": region, "probe_limit": probe_limit}
    match.game.find_sites = sites
    out = match.call(1, "find_sites", {"building": "hovel"})
    assert out["near"] == (10, 10) and out["probe_limit"] is None
    assert out["region"][10][0] <= 10 <= out["region"][10][1]
    assert not (out["region"][90][0] <= 90 <= out["region"][90][1])
    out = match.call(2, "find_sites", {"building": "hovel", "near_x": 80, "near_y": 90})
    assert out["near"] == (80, 90) and out["region"][90][0] <= 90 <= out["region"][90][1]


def test_runtime_warm_factory_reloads_and_preserves_saved_tick(monkeypatch, tmp_path):
    import bridge.server as server_module
    import bridge.game as game_module
    calls = []
    setup = []
    config = {"save": "test-save", "tick_budget": 100, "start_gold": 3000}
    (tmp_path / "test.json").write_text(json.dumps(config))
    monkeypatch.setenv("SCENARIO_DIR", str(tmp_path))
    monkeypatch.setenv("SCENARIO", "test")
    monkeypatch.setenv("BENCH_LOG_KEY", "test-key")
    class RuntimeGame:
        def __init__(self, scenario, seed, *, pid=None):
            self.save, self.saved_tick, self.pid = scenario["save"], 23, pid
        def _snapshot_stock(self):
            setup.append("snapshot")
    class RuntimeRef:
        def __init__(self, game, scenario, seed, key, data_dir, *, game_factory, scenario_loader, replay_dir=None):
            self.game, self.scenario, self.game_factory, self.tokens = game, scenario, game_factory, {1: "one", 2: "two"}
    monkeypatch.setattr(game_module, "Game", RuntimeGame)
    monkeypatch.setattr(server_module, "MatchReferee", RuntimeRef)
    monkeypatch.setattr(server_module, "disable_pvp_ai", lambda game, scenario: setup.append("ai_off"))
    monkeypatch.setattr(loader, "set_starting_gold", lambda game, memory, amount: setup.append(("gold", amount)))
    def reload(name, **kwargs):
        calls.append((name, kwargs))
        return 42
    monkeypatch.setattr(loader, "reload_save", reload)
    ref, _ = server_module.create_runtime()
    assert setup == ["ai_off", "snapshot", ("gold", 3000), "snapshot"]
    assert ref.scenario["scenario_name"] == "test"
    assert ref.scenario["scenario_sha256"] == hashlib.sha256((tmp_path / "test.json").read_bytes()).hexdigest()
    setup.clear()
    fresh = ref.game_factory(ref.game, config, 7)
    assert setup == ["ai_off", "snapshot", ("gold", 3000), "snapshot"]
    assert fresh.pid == 42
    assert calls[0][0] == "test-save" and calls[0][1]["start_tick"] == 23 and calls[0][1]["seed"] == 7


def test_player_selection_is_validated_and_resolves_null_orders(match):
    match.game.state = lambda player: {"units": [{"id": 1, "owner": 1}, {"id": 2, "owner": 2}]}
    assert match.call(1, "select", {"unit_ids": [1]}) == {"selected": [1]}
    with pytest.raises(GameError, match="not owned"):
        match.call(1, "select", {"unit_ids": [2]})
    match.call(1, "attack", {"unit_ids": None, "target_id": 3})
    assert match.game.attacks[-1] == (1, [1], 3)


def test_lord_health_cap_and_death():
    assert decide({1: True, 2: True}, 100, 100, cap_rule="lord_health", health={1: 90, 2: 70}, full_health={1: 100, 2: 100})["winner"] == 1
    assert decide({1: False, 2: True}, 1, 100)["winner"] == 2


@pytest.mark.parametrize("other_hp,first_wins", [(1499, True), (1500, False), (1501, False)])
def test_lord_health_draw_boundary_is_normalized_and_seat_symmetric(other_hp, first_wins):
    # 800/1000 vs 1500/2000 is exactly five percentage points, still a draw.
    for first, other in ((1, 2), (2, 1)):
        result = decide({1: True, 2: True}, 100, 100, cap_rule="lord_health",
                        health={first: 800, other: other_hp}, full_health={first: 1000, other: 2000})
        assert result["winner"] == (first if first_wins else None)


def test_lord_death_only_decide_scenario_and_referee(tmp_path):
    from pathlib import Path

    assert decide({1: True, 2: True}, 999999, None, cap_rule="lord_death") is None
    assert decide({1: True, 2: True}, 999999, 100, cap_rule="lord_death") is None
    assert decide({1: True, 2: False}, 999999, None, cap_rule="lord_death") == {"reason": "lord dead", "winner": 1}
    assert decide({1: False, 2: False}, 50, None, cap_rule="lord_death") == {"reason": "both lords dead", "winner": None}

    scenario_path = Path(__file__).resolve().parents[1] / "bridge" / "scenarios" / "pvp-ltn-lord-death.json"
    assert scenario_path.exists()
    scenario = json.loads(scenario_path.read_text(encoding="utf-8"))
    assert scenario["tick_budget"] is None
    assert scenario["cap_rule"] == "lord_death"

    game = FakeGame()
    game.budget = None
    ref = MatchReferee(game, {"ai_seat": 2, "slice_ticks": 50, "cap_rule": "lord_death"}, 1, b"secret", tmp_path)
    try:
        res = ref.call(1, "end_turn", {"max_ticks": 50})
        assert res["ticks_run"] == 50
        assert res["match_over"] is None
        assert game.tick == 50
    finally:
        ref.log.close()


def test_events_paginate_only_own_events(match):
    for i in range(3):
        match.log.write("event", player=1, type="month_end", month=i)
    match.log.write("event", player=2, type="month_end", month=99)
    page = match.call(1, "events", {"since": 0, "limit": 2})
    assert len(page["events"]) == 2 and page["has_more"]
    tail = match.call(1, "events", {"since": page["next_since"], "limit": 2})
    assert [e["month"] for e in tail["events"]] == [2]
    assert not tail["has_more"]


def test_http_auth_malformed_and_reset(tmp_path):
    def factory(old, scenario, seed):
        return FakeGame()
    ref = MatchReferee(FakeGame(), {"ai_seat": 2}, 1, b"secret", tmp_path, game_factory=factory)
    app = create_app(ref, b"secret")
    try:
        with TestClient(app) as client:
            assert client.get("/health").json()["ok"]
            assert client.post("/api/state", json={}).status_code == 401
            auth = {"Authorization": "Bearer " + ref.tokens[1]}
            compact = client.post("/api/commands", headers=auth, json={}).json()
            assert "build" in compact["commands"] and len(json.dumps(compact).encode()) < 4096
            tools = client.post("/api/commands", headers=auth, json={"format": "openai"}).json()
            assert any(tool["function"]["name"] == "build" for tool in tools)
            assert client.post("/api/state", headers=auth, content=b"{").status_code == 400
            assert client.post("/api/state", headers=auth, json=[]).status_code == 400
            assert client.post("/reset", json={}).status_code == 401
            admin = {"Authorization": "Bearer " + reset_token(b"secret")}
            assert client.post("/reset", headers=admin, content=b"{").status_code == 400
            assert client.post("/reset", headers=admin, json={"extra": 1}).status_code == 400
            old_path = ref.log.path
            ref.call(1, "end_turn", {"max_ticks": 2})
            response = client.post("/reset", headers=admin, json={"seed": 42})
            assert response.status_code == 200 and response.json()["seed"] == 42
            assert ref.game.tick == 0 and ref.slice == 0 and ref.log.path != old_path
    finally:
        ref.log.close()


def test_peace_movement_and_build_footprint_are_rejected_and_logged(tmp_path):
    ref = MatchReferee(FakeGame(), {"ai_seat": 2, "peace_ticks": 20}, 1, b"secret", tmp_path)
    try:
        with pytest.raises(GameError, match="own half"):
            ref._validate_order(1, "move", {"x": 90, "y": 90})
        with pytest.raises(GameError, match="own half"):
            ref.call(1, "build", {"building": "hovel", "x": 90, "y": 90})
        assert any(row.get("stage") == "submit" and row.get("ok") is False for row in entries(ref))
    finally:
        ref.log.close()


def test_alert_interrupt_respects_minimum_and_logs_event(tmp_path):
    ref = MatchReferee(FakeGame(), {"ai_seat": 2, "slice_ticks": 10, "alert_min_ticks": 5}, 1, b"secret", tmp_path)
    ref.game.pid = 1
    def observation(player):
        return {"threats": {}, "enemies": {}, "units": {}, "buildings": {},
                "lord": {"hp": 100 if ref.game.tick < 2 else 90}, "food": 1, "engines": set()}
    ref._observation = observation
    try:
        result = ref.call(1, "end_turn", {})
        assert result["ticks_run"] == 5
        assert result["alert"] == "Own lord damaged"
        assert any(row.get("type") == "match_alert" for row in entries(ref))
    finally:
        ref.log.close()


from types import SimpleNamespace

import pytest

from bridge import loader


def test_set_starting_gold_writes_and_checks_both_seats():
    values = {1: 10, 2: 20}
    real = SimpleNamespace(STOCK=100, STRIDE=1000, GOODS={"gold": 15})
    real.gold = lambda pid, player: values[player]
    def write(address, amount, pid):
        values[1 + (address - 160) // 1000] = amount
    real.ui_write = write
    assert loader.set_starting_gold(SimpleNamespace(pid=7), real, 3000) == (
        {1: 10, 2: 20}, {1: 3000, 2: 3000})


def test_set_starting_gold_rejects_failed_write():
    real = SimpleNamespace(STOCK=100, STRIDE=1000, GOODS={"gold": 15},
                           gold=lambda pid, player: 10, ui_write=lambda *a, **kw: None)
    with pytest.raises(RuntimeError, match="starting gold"):
        loader.set_starting_gold(SimpleNamespace(pid=7), real, 3000)


def test_equalize_flushes_before_settling():
    calls = []
    troops = [{"owner": 1, "id": 1, "type": 1}, {"owner": 2, "id": 2, "type": 2}]
    real = SimpleNamespace(UNIT_NAMES={1: "archer", 2: "spearman"}, STRIDE=100,
        POPULARITY_X100=1000, Terrain=lambda pid: object(),
        read_state=lambda pid, player: {"tax": 0, "popularity": 75},
        units=lambda pid: troops, buildings=lambda *a: [],
        set_tax=lambda *a, **kw: calls.append("tax"),
        advance=lambda *a: calls.append("advance"),
        ui_write=lambda *a, **kw: calls.append("popularity"))
    game = SimpleNamespace(pid=1, bt_names={}, start_tick=12,
        find_sites=lambda *a, **kw: [], build=lambda *a, **kw: None,
        disband=lambda *a, **kw: calls.append("disband"),
        flush_deferred_effects=lambda: calls.append("flush"),
        _resolve_pending=lambda: calls.append("resolve"))
    loader.equalize_start(game, real, {1: (1, 1), 2: (2, 2)})
    assert calls.index("flush") < calls.index("advance") < calls.index("resolve")
    assert calls.count("disband") == 2
    assert game.start_tick == 12 + loader.SETTLE_TICKS


def test_reload_warm_path_and_tick_validation(monkeypatch):
    r = loader.real
    values = {r.MENU: r.MENU_IN_GAME, r.MODAL: r.MODAL_NONE, r.RESOURCES: 1,
              r.LOAD_SEL_OFFSET: 0, r.LOAD_SEL_INDEX: 0, r.TICK: 42, r.PAUSED: 1}
    calls = []
    monkeypatch.setattr(r, "game_pid", lambda: "7")
    monkeypatch.setattr(r, "target_address", lambda pid: 1001)
    monkeypatch.setattr(r, "seed_slot_address", lambda pid: 1002)
    monkeypatch.setattr(r, "_memory", lambda pid: SimpleNamespace(address=lambda name: 1003))
    monkeypatch.setattr(r, "i32", lambda pid, addr: values[addr])
    monkeypatch.setattr(r, "write_i32", lambda pid, addr, value: calls.append((addr, value)))
    def xdo(*args):
        calls.append(args)
        if args == ("keyup", "Escape"):
            values[r.MODAL] = loader.MODAL_IN_GAME_OPTIONS
    monkeypatch.setattr(r, "_xdo", xdo)
    monkeypatch.setattr(r, "save_names", lambda pid: ["save"])
    monkeypatch.setattr(r, "wait_for", lambda pred, timeout, what: None if pred() else pytest.fail(what))
    def click(pid, xy, done, what):
        calls.append(xy)
        if xy == (512, 260):
            values[r.MODAL] = r.MODAL_LOAD
        elif xy == (306, 440):
            values[r.MODAL] = 0
        assert done()
    monkeypatch.setattr(r, "_click_until", click)
    monkeypatch.setenv("BENCH_DRAW_EVERY", "2")
    assert loader.reload_save("save", seed=123, start_tick=42) == "7"
    assert calls == [(1003, 1), (1001, 0), ("keydown", "Escape"), ("keyup", "Escape"),
                     (512, 260), (560, r.LOAD_ROW0_Y), (1002, 123),
                     (306, 440), (1003, 2), (r.SPEED, 1000)]
    values[r.MODAL] = loader.MODAL_IN_GAME_OPTIONS
    with pytest.raises(r.RealGameError, match="does not match original"):
        loader.reload_save("save", start_tick=41)


def test_reload_restarts_game_when_options_timeout(monkeypatch):
    r = loader.real
    calls = []
    monkeypatch.setattr(r, "game_pid", lambda: "7")
    monkeypatch.setattr(r, "target_address", lambda pid: 1001)
    monkeypatch.setattr(r, "_memory", lambda pid: SimpleNamespace(address=lambda name: 1003))
    monkeypatch.setattr(r, "i32", lambda pid, addr: r.MENU_IN_GAME if addr == r.MENU else (0 if addr == r.MODAL else 42))
    monkeypatch.setattr(r, "write_i32", lambda *args: calls.append(("write", args)))
    monkeypatch.setattr(r, "_xdo", lambda *args: calls.append(("xdo", args)))
    def wait(pred, timeout, what):
        if what == "Game Options dialog":
            raise r.RealGameError("timeout")
        assert pred()
    monkeypatch.setattr(r, "wait_for", wait)
    monkeypatch.setattr(r, "_proc", lambda *args: "")
    monkeypatch.setattr(loader.os, "kill", lambda *args: calls.append(("kill", args)))
    monkeypatch.setattr(loader.subprocess, "Popen", lambda *args, **kw: calls.append(("popen", args, kw)))
    monkeypatch.setattr(loader, "load_save", lambda *args, **kw: calls.append(("load", args, kw)) or "8")
    monkeypatch.setitem(r._process_memories, "7", SimpleNamespace(close=lambda: calls.append(("close",))))
    assert loader.reload_save("save", seed=3, start_tick=42) == "8"
    assert "7" not in r._process_memories
    assert [entry[0] for entry in calls] == ["write", "write", "xdo", "xdo", "kill", "close", "popen", "load"]
    assert calls[-2][1][0] == ["wine", "Stronghold Crusader.exe", "--ucp-no-security"]


from bridge.view import Camera, ViewRedactor, ascii_map, paginate_events, redact_state


def camera():
    at = {(y, x): (x, y) for y in range(100) for x in range(100)}
    return Camera({v: k for k, v in at.items()}, at, (50, 50))


def test_state_summarizes_all_units_and_filters_enemy():
    cam = camera()
    own = [{"id": i, "owner": 1, "type": "archer"} for i in range(150)]
    enemies = [{"id": 200, "owner": 2, "type": 3, "x": 50, "y": 50, "hp": 10},
               {"id": 201, "owner": 2, "type": 3, "x": 99, "y": 99, "hp": 10}]
    result = redact_state({"units": own, "gold": 20, "order_cap": 3}, 1, cam, enemies, [], {3: "knight"}, set())
    assert result["unit_count"] == 151
    assert sum(row["count"] for row in result["unit_summary"]) == 151
    assert result["minimap"] == [[96, 96, 2]]
    assert result["order_cap"] == 3


def test_event_pages_are_private_and_complete():
    events = [{"seq": i, "player": 1 if i % 2 else 2, "type": "lord_died"} for i in range(1, 120)]
    first = paginate_events(events, 1, limit=50)
    second = paginate_events(events, 1, since=first["next_since"], limit=50)
    assert first["has_more"] and not second["has_more"]
    assert [e["seq"] for e in first["events"] + second["events"]] == list(range(1, 120, 2))


def test_map_default_and_maximum_size():
    class Terrain:
        def char(self, x, y, names, view_version):
            assert view_version == 2
            return "."
    cam = camera()
    default = ascii_map(Terrain(), cam).splitlines()
    assert len(default) == 81 and all(len(row) == 81 for row in default)
    bounded = ViewRedactor(1, cam).ascii_map(Terrain(), x0=0, y0=0, x1=399, y1=399).splitlines()
    assert len(bounded) == 120 and all(len(row) == 120 for row in bounded)


from unittest.mock import mock_open, patch

import pytest

from bridge import memory
from bridge.world import Terrain


def test_hook_addresses_cached_after_complete_log_and_reset_on_attach():
    log = "[bench-bridge]: tick hook installed; advance target at 0xABC\n[bench-bridge]: command mailbox at 0xDEF\n[bench-bridge]: market sales at 0x123\n"
    reader = mock_open(read_data=log)
    with patch("builtins.open", reader):
        mem = memory.GameMemory(10)
        assert mem.address("advance target") == 0xABC
        assert mem.address("command mailbox") == 0xDEF
        assert reader.call_count == 1
        mem.attach(11)
        assert mem.address("market sales") == 0x123
        assert reader.call_count == 2


def test_incomplete_log_is_not_cached():
    logs = iter(["", "market sales at 0x123\n"])
    def open_log(*args, **kwargs):
        return mock_open(read_data=next(logs))()
    with patch("builtins.open", open_log):
        mem = memory.GameMemory(10)
        with pytest.raises(memory.RealGameError):
            mem.address("market sales")
        assert mem.address("market sales") == 0x123


def test_short_reads_are_not_silently_decoded():
    mem = memory.GameMemory(10)
    with patch.object(mem, "_open", return_value=3), patch.object(memory.os, "pread", return_value=b"\x01"):
        with pytest.raises(memory.RealGameError, match="short process memory read"):
            mem.i32(42)


def test_world_v2_wall_precedes_building_and_terrain():
    terrain = Terrain.__new__(Terrain)
    terrain.tile = lambda x, y: 0
    terrain.logic = [memory.L_WALL]
    terrain.building = [1]
    terrain.logic2 = [0]
    assert terrain.char(0, 0, {1: "hovel"}) == "#"
    terrain.logic[0] = 0
    assert terrain.char(0, 0, {1: "hovel"}) == "h"
    terrain.building[0] = 0
    assert terrain.char(0, 0, {}) == "~"


"""Submission validation against paused-turn reservations."""
import io
import struct

import pytest

import bridge.game as game_module
from bridge.errors import GameError
from bridge.game import EffectBuffer, Game, ReservationOverlay


def paused_game():
    game = Game.__new__(Game)
    game.finished = game.rt_runout = False
    game.game_over = None
    game.realtime = False
    game._mvm_paused = True
    game.view_version = 2
    game.level = 5
    game.pid = 123
    game.reservations = ReservationOverlay()
    game._reserved = game.reservations.resources
    game._pending = game.reservations.tiles
    game._pending_walls = game.reservations.walls
    game._stock_snapshot = {1: {"wood": 10, "stone": 10, "gold": 10, "iron": 0, "pitch": 0}}
    game._wall_carry = {1: 0}
    game.effect_buffer = EffectBuffer()
    game._check_budget = lambda: None
    return game


def test_build_rejects_combined_overspend_before_effect(monkeypatch):
    game = paused_game()
    game.decorations = {}
    game.building_names = ["hovel"]
    game.menu = None
    class Terrain:
        def site_error(self, *args):
            return None
    game._terrain_snapshot = Terrain()
    monkeypatch.setattr(game_module, "game_refuses", lambda *a, **k: None)
    class CostFile(io.BytesIO):
        def seek(self, offset, whence=0):
            return super().seek(0)
    monkeypatch.setattr("builtins.open", lambda *a, **k: CostFile(struct.pack("<5i", 6, 0, 0, 0, 0)))
    game.build("hovel", 1, 1)
    with pytest.raises(GameError, match="needs 6 wood"):
        game.build("hovel", 20, 20)
    assert len(game.effect_buffer.effects) == 1
    assert game._available_stock(1)["wood"] == 4


def test_wall_overlap_is_rejected_before_second_effect():
    game = paused_game()
    game.wall_kinds = {"wall": 0}
    class Terrain:
        logic = [0] * 10000
        def tile(self, x, y):
            return y * 100 + x
        def free(self, i):
            return True
    game._terrain_snapshot = Terrain()
    game.build_wall(1, 1, 3, 1)
    with pytest.raises(GameError, match="queued this turn"):
        game.build_wall(3, 1, 3, 3)
    assert len(game.effect_buffer.effects) == 1
    assert len(game._pending_walls) == 1


def test_nonfarmable_site_rejected_before_game_placement(monkeypatch):
    game = paused_game()
    game.decorations = {}
    game.building_names = ["wheat_farm"]
    class Terrain:
        def site_error(self, *args):
            return "not farmable"
    game._terrain_snapshot = Terrain()
    monkeypatch.setattr(game_module, "game_refuses", lambda *a, **k: pytest.fail("must not query engine"))
    with pytest.raises(GameError, match="not farmable"):
        game.build("wheat_farm", 1, 1)
    assert not game.effect_buffer.effects


def test_unreachable_stationary_attack_emits_warning(monkeypatch):
    game = paused_game()
    game.budget = 10
    game.start_tick = 0
    game.match_over = False
    game.events = []
    game._slice_attacks = [{"player": 1, "target_id": 2, "target_hp": 100,
                            "positions": {1: (3, 4)}}]
    tick = [0]
    monkeypatch.setattr(game_module, "i32", lambda *a: tick[0])
    game._run = lambda n: tick.__setitem__(0, tick[0] + n)
    game._resolve_pending = lambda: None
    game._reachable = lambda *a, **k: False
    monkeypatch.setattr(game_module, "units", lambda pid: [
        {"id": 1, "hp": 100, "x": 3, "y": 4},
        {"id": 2, "hp": 100, "x": 8, "y": 8},
    ])
    game.advance_observed(1, lambda: False)
    assert game.events == [{"type": "order_stalled", "tick": 1, "player": 1,
                            "reason": "unreachable_target", "target_id": 2, "units": [1]}]
    assert game._slice_attacks == []


"""Offline regression checks for reload fallback process handling."""
import signal
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from bridge import loader


class WaitError(Exception):
    pass


@pytest.mark.parametrize("timeout,menu_wait", [(180, 5), (2, 2)])
@pytest.mark.parametrize("term_exits", [True, False])
def test_reload_fallback_waits_for_exit_before_restart(monkeypatch, timeout, menu_wait, term_exits):
    events = []
    cached = SimpleNamespace(close=lambda: events.append("close"))
    waits = 0

    def wait_for(predicate, duration, description):
        nonlocal waits
        waits += 1
        events.append(("wait", duration, description))
        if waits == 1 or (waits == 2 and not term_exits):
            raise WaitError(description)
        assert predicate()

    real = SimpleNamespace(
        RealGameError=WaitError, game_pid=lambda: 42, target_address=lambda pid: 0,
        write_i32=lambda *args: None, i32=lambda pid, address: 12,
        MENU=1, MENU_IN_GAME=2, MODAL=3, MODAL_OPTIONS=4, TICK=5,
        wait_for=wait_for, _proc=lambda *args: None,
        _process_memories={"42": cached},
    )
    monkeypatch.setattr(loader, "real", real)
    monkeypatch.setattr(loader.os, "kill", lambda pid, sig: events.append(("kill", pid, sig)))
    monkeypatch.setattr(loader.subprocess, "Popen", lambda *args, **kwargs: events.append("spawn"))
    monkeypatch.setattr(loader, "load_save", lambda *args, **kwargs: 43)
    assert loader.reload_save("save", timeout=timeout) == 43
    assert events[0] == ("wait", menu_wait, "Game Options dialog")
    assert events[1:3] == [("kill", 42, signal.SIGTERM), ("wait", 5, "game process to exit")]
    if not term_exits:
        assert events[3:5] == [("kill", 42, signal.SIGKILL), ("wait", 5, "game process to exit")]
    assert events[-2:] == ["close", "spawn"]


def test_reload_does_not_restart_if_kill_is_not_confirmed(monkeypatch):
    real = SimpleNamespace(
        RealGameError=WaitError, game_pid=lambda: 42, target_address=lambda pid: 0,
        write_i32=lambda *args: None, i32=lambda *args: 0,
        MENU=1, MENU_IN_GAME=2, MODAL=3, MODAL_OPTIONS=4,
        wait_for=Mock(side_effect=WaitError("timeout")), _process_memories={},
    )
    kill = Mock()
    spawn = Mock()
    monkeypatch.setattr(loader, "real", real)
    monkeypatch.setattr(loader.os, "kill", kill)
    monkeypatch.setattr(loader.subprocess, "Popen", spawn)
    with pytest.raises(WaitError):
        loader.reload_save("save")
    assert [call.args[1] for call in kill.call_args_list] == [signal.SIGTERM, signal.SIGKILL]
    spawn.assert_not_called()


from starlette.testclient import TestClient

from bridge.server import create_app, reset_token


class Referee:
    def __init__(self):
        self.scenario = {"scenario_name": "first"}
        self.calls = []

    def player(self, request):
        return 1

    def call(self, player, cmd, args):
        self.calls.append((player, cmd, args))
        return {"args": args}

    def reset(self, **args):
        self.calls.append(args)
        self.scenario = {"scenario_name": "second"}
        return {"args": args}


def test_empty_bodies_and_scenario_health():
    ref = Referee()
    with TestClient(create_app(ref, b"key")) as client:
        assert client.get("/health").json() == {"ok": True, "scenario": "first"}
        assert client.post("/api/state", content=b"").json() == {"args": {}}
        admin = {"Authorization": "Bearer " + reset_token(b"key")}
        assert client.post("/reset", headers=admin, content=b"").json() == {"args": {}}
        assert client.get("/health").json()["scenario"] == "second"
        assert client.post("/api/state", content=b" ").status_code == 400
        assert client.post("/reset", headers=admin, content=b" ").status_code == 400
        assert ref.calls == [(1, "state", {}), {}]


def test_health_unavailable():
    with TestClient(create_app(Referee(), b"key")) as client:
        client.app.state.referee = None
        assert client.get("/health").json() == {"ok": False}


def test_timeout_starts_when_first_player_ends_and_rows_correlate(match):
    import time
    match.timeout = 0.15
    time.sleep(0.2)
    with ThreadPoolExecutor(max_workers=1) as pool:
        first = pool.submit(match.call, 1, "end_turn", {})
        with match.condition:
            assert match.condition.wait_for(lambda: 1 in match.ready, timeout=1) or 1 in match.ready
        assert match.slice == 0
        match.call(2, "end_turn", {})
        first.result(timeout=1)
    match.call(1, "attack", {"unit_ids": [1], "target_id": 2})
    with ThreadPoolExecutor(max_workers=1) as pool:
        first = pool.submit(match.call, 1, "end_turn", {})
        with match.condition:
            assert match.condition.wait_for(lambda: 1 in match.ready, timeout=1) or 1 in match.ready
        match.call(2, "end_turn", {})
        result = first.result(timeout=1)["results"][0]
    rows = entries(match)
    submission = next(row for row in rows if row["kind"] == "submission" and row["ok"])
    command = next(row for row in rows if row["kind"] == "command")
    assert result["cmd"] == submission["cmd"] == command["cmd"] == "attack"
    # The global input_seq (log position, so arrival order) is the signed rows' join key; public results omit it.
    assert "input_seq" not in result and submission["input_seq"] == command["input_seq"]
    assert result["queue_order"] == submission["queue_order"] == command["queue_order"] == 0


def test_referee_rejects_merit(match):
    with pytest.raises(GameError, match="merit"):
        match.call(1, "report", {"page": "merit"})


def test_timeout_excludes_180_seconds_before_first_end(match, monkeypatch):
    import bridge.referee as referee
    clock = [0.0]
    monkeypatch.setattr(referee.time, "monotonic", lambda: clock[0])
    clock[0] = 181.0
    with ThreadPoolExecutor(max_workers=1) as pool:
        first = pool.submit(match.call, 1, "end_turn", {})
        with match.condition:
            assert match.condition.wait_for(lambda: 1 in match.ready, timeout=1) or 1 in match.ready
        assert match.slice == 0
        match.call(2, "end_turn", {})
        first.result(timeout=1)


def test_match_end_health_reaches_cap_score(tmp_path):
    from eval.cap_score import score_game
    game = FakeGame()
    game.budget = 10
    outcome = {"reason": "lord health", "winner": 1, "health": {"1": 90, "2": 40}, "full_health": {"1": 100, "2": 80}}
    game.match_result = lambda: outcome if game.tick >= game.budget else None
    ref = MatchReferee(game, {"ai_seat": 2, "slice_ticks": 10}, 1, b"test", tmp_path)
    try:
        ref.call(1, "end_turn", {})
        score = score_game(entries(ref))
        assert score["vector"]["lord_health_margin"] == pytest.approx(.4)
    finally:
        ref.log.close()


@pytest.mark.parametrize("player,expected", [(1, (200, 205)), (2, (198, 207))])
def test_peace_line_read_and_refusals(match, player, expected):
    from bridge.referee import match_own_half

    match.keeps = {1: (261, 195), 2: (134, 204)}
    match.peace = 2400
    point = match.call(player, "nearest_legal_point", {"x": 200, "y": 205})
    assert (point["x"], point["y"]) == expected
    assert match_own_half(match.keeps, player, *expected)
    assert not match.queues[player]
    assert match.admission == "by-slice"
    match._validate_order(player, "move", point)
    if player == 1:
        return
    for cmd, args in [
        ("move", {"x": 200, "y": 205}),
        ("move", {**point, "waypoints": [[200, 205]]}),
        ("patrol", {"points": [[134, 204], [200, 205]]}),
        ("build", {"building": "hovel", "x": 200, "y": 205}),
        ("build_wall", {"x1": 134, "y1": 204, "x2": 200, "y2": 205}),
    ]:
        with pytest.raises(GameError, match=r"nearest legal point on your side: \(198, 207\)"):
            match._validate_order(player, cmd, args)
    match.game.tick = match.peace
    match._validate_order(player, "move", {"x": 200, "y": 205})


@pytest.mark.parametrize("distance", [54, 55])
def test_attack_receipts_match_buffered_instruction(tmp_path, distance):
    from bridge.game import ATTACK, MOVE
    from crusader import Game as SDKGame
    from unittest.mock import patch

    game = Game.__new__(Game)
    game.finished = game.game_over = game.rt_runout = False
    game.budget, game.pid, game._mvm_paused = None, 123, True
    game.allies, game._slice_attacks = set(), []
    game.unit_names = {22: "archer", 25: "spearman", 55: "lord"}
    game._units_snapshot = [
        dict(id=1, owner=1, type=22, x=0, y=10, hp=100),
        dict(id=2, owner=1, type=25, x=5, y=10, hp=100),
        dict(id=3, uid=33, owner=2, type=55, x=distance, y=10, hp=100),
    ]
    queued = []
    game._select = lambda ids, player: tuple(ids)
    game._queue_command = lambda *args, **kw: queued.append((args, kw))
    game._note_order = lambda *args, **kw: None
    fake = FakeGame()
    fake.attack = game.attack
    ref = MatchReferee(fake, {"ai_seat": 2}, 1, b"test", tmp_path)
    try:
        # Replace only the socket transport. Exercise the real ASGI routes and SDK decoder.
        with TestClient(create_app(ref, b"test")) as http, patch("http.client.HTTPConnection") as conn:
            def request(method, path, body, headers):
                response = http.request(method, path, content=body, headers=headers)
                conn.return_value.getresponse.return_value.status = response.status_code
                conn.return_value.getresponse.return_value.read.return_value = response.content

            conn.return_value.request.side_effect = request
            sdk = SDKGame("http://testserver", ref.tokens[1])
            reply = sdk.attack([2, 1], 3)
            assert reply["queued"] is True and reply["queue_order"] == 0
            result, = sdk.end_turn(max_ticks=1)["results"]
            assert result["queue_order"] == reply["queue_order"]
        assert result["cmd"] == "attack" and result["ok"]
        receipt = result["result"]
        if distance == 54:
            assert reply == {"queued": True, "queue_order": 0}
            assert receipt["queued"] == "attack" and "converted_to_move" not in result
            instruction = (ATTACK, (2, 1), 4, 3, 33)
        else:
            assert reply["converted_to_move"] is result["converted_to_move"] is True
            assert reply["conversion"] == receipt and receipt["converted_to_move"]
            assert receipt["queued"] == "move" and "re-issue" in receipt["note"]
            assert (receipt["reference_type"], receipt["reference_id"]) == ("archer", 1)
            assert (receipt["distance"], receipt["threshold"]) == (55, 54)
            instruction = (MOVE, (2, 1), 55, 10, 0, 1)
        assert queued == [(instruction, {"pid": 123, "player": 1})]
    finally:
        ref.log.close()


@pytest.mark.parametrize("seat,request_xy,expected", [(1, (11, 10), (10, 10)), (2, (9, 10), (9, 11))])
def test_nearest_point_bisector_and_equal_distance(seat, request_xy, expected):
    from bridge.referee import nearest_legal_point

    keeps = {1: (5, 5), 2: (15, 15)}  # x+y == 20 belongs to both.
    assert nearest_legal_point(keeps, seat, 12, 8) == (12, 8)
    # Both one-tile corrections have the same distance. Lower x wins.
    assert nearest_legal_point(keeps, seat, *request_xy) == expected


def test_unit_refusals_point_at_fields_the_react_view_keeps():
    """ReAct drops state()['units'], so recovery hints must name own_units / enemy_units."""
    from bridge.game import RealGameError

    game = Game.__new__(Game)
    game.finished = game.rt_runout = game.game_over = False
    game.mission = False
    game.unit_names = {22: "archer"}
    game._check_units = lambda: [dict(id=7, owner=2, type=22, hp=100, x=1, y=1)]
    with pytest.raises(RealGameError) as exc:
        game._own_army([7], player=1)
    assert "state()['own_units']" in str(exc.value) and "state()['units']" not in str(exc.value)
    source = open("bridge/game.py").read()
    assert "state()['units']" not in source
    assert "see state()['enemy_units']" in source
