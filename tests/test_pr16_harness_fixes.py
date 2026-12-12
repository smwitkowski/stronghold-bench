import json
from types import SimpleNamespace as NS

import pytest

from bridge.commands import openai_tools
from env.opponents import LLMOpponent, MalformedTurnForfeit


def test_unknown_tool_is_not_dispatched_and_transcript_has_zero_slice(tmp_path):
    call = NS(id="1", function=NS(name="not_a_tool", arguments="{}"))
    message = NS(content=None, tool_calls=[call])
    response = NS(id="g", choices=[NS(message=message, finish_reason="tool_calls")], usage=None)
    client = NS(chat=NS(completions=NS(create=lambda **kwargs: response)))
    path = tmp_path / "messages.jsonl"
    bot = LLMOpponent("model", client=client, max_consecutive_malformed=1, max_requests=1,
                      transcript_path=path, match_id="m")
    class Game:
        def state(self): return {}
        def _call(self, name, **kwargs):
            assert name == "events"
            return {}
    with pytest.raises(MalformedTurnForfeit):
        bot.step(Game())
    row = json.loads(path.read_text())
    assert row["slice"] == 0
    assert row["tool_results"][0]["result"]["stage"] == "parse"


def _run_state_round(path, dispatch_error=None):
    call = NS(id="1", function=NS(name="state", arguments="{}"))
    response = NS(choices=[NS(message=NS(content=None, tool_calls=[call]), finish_reason="tool_calls")], usage=None)
    client = NS(chat=NS(completions=NS(create=lambda **kwargs: response)))
    bot = LLMOpponent("model", client=client, transcript_path=path, max_requests=1)

    class Game:
        def state(self): return {}
        def _call(self, name, **kwargs):
            if name == "events": return {}
            assert name == "state"
            if dispatch_error is not None:
                raise dispatch_error
            return {}

    bot.step(Game())


def test_transcript_keeps_partial_round_on_dispatch_error(tmp_path):
    path = tmp_path / "messages.jsonl"
    with pytest.raises(RuntimeError, match="dispatch failed"):
        _run_state_round(path, RuntimeError("dispatch failed"))
    assert json.loads(path.read_text())["tool_calls"][0]["function"]["name"] == "state"


@pytest.mark.parametrize("error_type", [RuntimeError, KeyboardInterrupt])
def test_transcript_failure_preserves_dispatch_error(tmp_path, error_type):
    error = error_type("dispatch failed")
    with pytest.raises(error_type) as caught:
        _run_state_round(tmp_path, error)  # A directory cannot be opened for append.
    assert caught.value is error


def test_transcript_failure_propagates_after_successful_dispatch(tmp_path):
    with pytest.raises(IsADirectoryError):
        _run_state_round(tmp_path)


def test_food_filter_uses_actual_scenario_save():
    for save in ("bench-skirmish-v1", "bench-mvm-ltn-v1"):
        names = {t["function"]["name"] for t in openai_tools({"save": save}, llm=True)}
        assert "set_food_allowed" not in names
    names = {t["function"]["name"] for t in openai_tools({"save": "mission"}, llm=True)}
    assert "set_food_allowed" in names


def test_verify_directory_reads_normal_and_error_logs(tmp_path, capsys):
    from eval.verify import main
    (tmp_path / "results.jsonl").write_text(json.dumps({"match_id": "m"}) + "\n")
    for suffix, kind in ((".jsonl", "order_stalled"), (".error.jsonl", "trade_refused")):
        (tmp_path / ("m" + suffix)).write_text(json.dumps({"kind": "event", "type": kind}) + "\n")
    main([str(tmp_path)])
    assert json.loads(capsys.readouterr().out)["events"] == {"order_stalled": 1, "trade_refused": 1}
    (tmp_path / "m.error.jsonl").write_bytes((tmp_path / "m.jsonl").read_bytes())
    main([str(tmp_path)])
    assert json.loads(capsys.readouterr().out)["events"]["order_stalled"] == 1


@pytest.mark.parametrize("positions,stalled", [([(9, 9)], False), ([(8, 8)], True), ([(8, 8), (10, 9)], False)])
def test_wall_stall_requires_all_attackers_not_adjacent(monkeypatch, positions, stalled):
    import bridge.game as module
    class Game(module.Game):
        @property
        def tick(self): return self._tick
    game = Game.__new__(Game)
    game.pid, game._tick, game.budget = 1, 0, None
    game.finished, game.rt_runout, game.game_over, game.match_over = False, False, None, False
    game.events = []
    game._run = lambda n: setattr(game, "_tick", game._tick + n)
    game._resolve_pending = lambda: None
    game._slice_attacks = [{"player": 1, "wall": (10, 10), "positions": {i: p for i, p in enumerate(positions)}}]
    monkeypatch.setattr(module, "units", lambda pid: [{"id": i, "x": p[0], "y": p[1], "hp": 10} for i, p in enumerate(positions)])
    class Terrain:
        def __init__(self, pid): self.logic = {0: module.L_WALL}
        def tile(self, x, y): return 0
    monkeypatch.setattr(module, "Terrain", Terrain)
    game.advance_observed(1, lambda: False)
    assert bool(game.events) is stalled


def test_continue_on_error_preserves_usage_from_failed_match(tmp_path, monkeypatch):
    import env.container
    import env.opponents
    import eval.league as league
    class Client:
        def close(self): pass
    class Container:
        log_key = "key"
        def __init__(self, **kwargs): pass
        def __enter__(self): return self
        def __exit__(self, *args): pass
        def client(self, player): return Client()
        def logs(self, directory): pass
    class Bot:
        request_count = 0
        def __init__(self, meter): self.meter = meter
        def step(self, game):
            charge = self.meter.reserve("model", 100, 10)
            self.meter.record_actual("model", 50, 5, reserved_charge=charge)
            self.request_count = 1
            raise RuntimeError("crash after request")
    monkeypatch.setattr(env.container, "BridgeContainer", Container)
    monkeypatch.setattr(env.opponents, "make_opponent", lambda spec, **kwargs: Bot(kwargs["meter"]))
    row = {"match_id": "m", "scenario": "pvp-ltn-fast", "seed": 1, "p1": "llm:model", "p2": "cpu"}
    path = league.run_league([row], tmp_path, league.run_match, prices={"model": (10, 20)}, continue_on_error=True)
    result = json.loads(path.read_text())
    assert result["status"] == "error"
    assert result["requests"] == 1
    assert result["cost"] == pytest.approx(0.0006)
    assert result["actual_cost"] == pytest.approx(0.0006)
