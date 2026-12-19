import hashlib
import json
from contextlib import closing, contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace as NS

import pytest
from pydantic import ValidationError

from crusader import CrusaderError
from env.opponents import MalformedTurnForfeit, make_opponent
from env.repl_opponent import TurnSubmission
from eval.league import BudgetMeter
from repl.runtime import RESTART
from test_repl_sandbox import docker_image


class Client:
    def __init__(self, *code):
        self.code = iter(code)
        self.chat = NS(completions=self)
        self.requests = []

    def create(self, **request):
        self.requests.append(request)
        if request["tools"] is None:
            msg = NS(content="private answer")
        else:
            assert [t["function"]["name"] for t in request["tools"]] == ["run_python"]
            code = next(self.code)
            args = json.dumps({"code": code}) if code is not None else "{"
            msg = NS(content=None, tool_calls=[NS(id="call", function=NS(name="run_python", arguments=args))])
        return NS(choices=[NS(message=msg)], usage=NS(prompt_tokens=10, completion_tokens=5))


class Game:
    def __init__(self):
        self.orders = []
        self.reads = 0

    def state(self):
        self.reads += 1
        return dict(tick=200, idle_peasants=2, gold=0)

    def look(self, x, y):
        return dict(x=x, y=y)

    def find_sites(self, building, limit, near_x=4, near_y=5):
        return [dict(x=near_x, y=near_y)]

    def _call(self, name, since, limit):
        assert name == "events"
        return {"events": [{"seq": since + 1}]}

    def build(self, **args):
        self.orders.append(("build", args))
        return {"queued": True}

    def recruit(self, **args):
        self.orders.append(("recruit", args))
        raise CrusaderError("insufficient gold", status=400)


@contextmanager
def bot(*code, **kwargs):
    with TemporaryDirectory() as directory:
        kwargs.setdefault("meter", BudgetMeter(Path(directory) / "spend.jsonl", 1, {"test": [1, 1]}))
        with closing(make_opponent("repl:test", client=Client(*code), sandbox="subprocess", **kwargs)) as agent:
            yield agent


@pytest.mark.parametrize("player,digest", [
    (1, "5be70961fc9d20eb063684d196cdf8243bb48fc6723c2f165ddbed775d139fae"),
    (2, "a77b2342105cc1135200090d9850b491b6c61f9bc82f80d485597b7c4e73c410"),
])
def test_main_prompt(player, digest):
    agent = make_opponent("llm:test", player=player, client=Client())
    assert hashlib.sha256(agent.system_prompt.encode()).hexdigest() == digest


@pytest.mark.parametrize("order", [
    dict(cmd="end_turn"), dict(cmd="Build"), dict(cmd="state"), dict(cmd="set_tax", level=9),
    dict(cmd="set_tax", level=True), dict(cmd="set_rations", level="lots"),
    dict(cmd="trade", good="cash", qty=1), dict(cmd="recruit", unit="archer", count=0),
    dict(cmd="recruit", unit="elf"), dict(cmd="build", building="unknown", x=0, y=0),
    dict(cmd="build", building="hovel", x=400, y=0), dict(cmd="stop", unit_ids=[]),
    dict(cmd="man", engineer_ids=[], engine_id=1), dict(cmd="stop", unit_ids=None),
    dict(cmd="patrol", unit_ids=[2], points=[[1, -1]]), dict(cmd="set_tax", level=1, player=2),
])
def test_schema(order):
    with pytest.raises(ValidationError):
        TurnSubmission(orders=[order])


def test_signed_trade_and_note_limit():
    TurnSubmission(orders=[dict(cmd="trade", good="wood", qty=-5)])
    with pytest.raises(ValidationError):
        TurnSubmission(orders=[], note="a"*1001)


def test_arena_retry_and_ordered_refusals(tmp_path):
    game = Game()
    path = tmp_path / "seat.messages.jsonl"
    with bot("""s = state()
assert events()[0]['seq'] == 1
site = find_sites('hovel', near=(12, 9))[0]
assert look(12, 9) == site
orders = [dict(cmd='recruit', unit='archer', count=s['idle_peasants']), dict(cmd='build', building='hovel', **site)]
submit_turn(orders + [dict(cmd='set_tax',level=10)])""",
             "submit_turn(orders, 'private plan')",
             """assert LAST_TURN_RESULTS == last_turn_results()
assert [r['error'] for r in LAST_TURN_RESULTS] == ['insufficient gold','contested']
assert events()[0]['seq'] == 2 and site['x'] == 12
submit_turn([])""", transcript_path=path) as agent:
        agent.step(game)
        assert game.reads == 1 and [cmd for cmd, _ in game.orders] == ["recruit", "build"]
        agent.resolved({"results": [{"ok": False, "error": "contested"}]})
        agent.step(game)
        assert agent.request_count == 3 and agent.consecutive_malformed == 0
    rows = [json.loads(line) for line in path.read_text().splitlines()]
    assert "level" in rows[0]["tool_results"][0]["result"]["stderr"]
    assert [s["phase"] for s in rows[0]["timing_spans"]] == ["model", "tool"]


@pytest.mark.parametrize("code,rounds", [(None, 1), ("pass", 6)])
def test_misses(code, rounds):
    game = Game()
    with bot(*([code] * (3*rounds))) as agent:
        agent.step(game)
        agent.step(game)
        with pytest.raises(MalformedTurnForfeit):
            agent.step(game)
        assert agent.request_count == 3*rounds and not game.orders
        assert "Missed submit_turn" in agent.messages[-1]["content"]


def test_restart_and_reset_streak():
    with bot("x=1; raise SystemExit", "assert 'x' not in globals(); submit_turn([])", max_requests=1) as agent:
        agent.step(Game())
        agent.step(Game())
        assert agent.consecutive_malformed == 0
        assert RESTART in str(agent.messages)


def test_query_meter_and_privacy(tmp_path):
    path = tmp_path / "seat.messages.jsonl"
    meter = BudgetMeter(tmp_path / "spend.jsonl", 1, {"test": [1, 1]})
    with bot("print('private output'); reply = llm_query('private question'); submit_turn([])",
             meter=meter, match_id="match", transcript_path=path, timing_clock=None) as agent:
        agent.step(Game())
        assert agent.sub_llm_calls == 1 and agent.client.requests[1]["tools"] is None
        assert agent.client.requests[1]["model"] == "test"
        assert all(0 < req["timeout"] < agent.session.rpc for req in agent.client.requests)
        assert "private answer" not in str(agent.messages)
    assert float(meter.cost) == 0.000030
    assert "timing_spans" not in path.read_text()
    assert all(s in path.read_text() for s in ("private question", "private answer", "private output"))
    for file in ("spend.jsonl", "usage.jsonl"):
        assert "private" not in (tmp_path / file).read_text()
        sub = [row for row in map(json.loads, (tmp_path / file).read_text().splitlines()) if row.get("subcall")]
        assert sub and all((r["match_id"], r["player"], r["slice"], r["round"]) == ("match", 2, 0, 1)
                           for r in sub)


def test_parent_budget_denied_before_dispatch(tmp_path):
    with bot("submit_turn([])", meter=BudgetMeter(tmp_path / "spend.jsonl", 0, {"test": [1, 1]})) as agent:
        with pytest.raises(ValueError, match="league budget exceeded"):
            agent.step(Game())
        assert not agent.client.requests


def proof(**kwargs):
    game = Game()
    with closing(make_opponent("repl:mock-scripted", player=1, **kwargs)) as agent:
        agent.step(game)
        agent.resolved({"results": []})
        agent.step(game)
        assert agent.request_count == 3 and agent.sub_llm_calls == 0
        assert [cmd for cmd, _ in game.orders] == ["recruit", "build"]
    assert agent.session.worker is None


def test_campaign_mock():
    proof(sandbox="subprocess")


def test_docker_mock(docker_image):
    proof()


def test_skills_client_rebound_each_slice():
    from eval.skills.runner import turn_client

    with bot("read = state; saved = read(); submit_turn([])",
             "assert read() == saved; submit_turn([])") as agent:
        for _ in range(2):
            game = Game()
            proxy, close = turn_client(game)
            try:
                agent.step(proxy)
            finally:
                close()
            assert game.reads == 1 and agent.consecutive_malformed == 0
            agent.resolved({"results": []})


def test_injected_client_requires_meter():
    with pytest.raises(ValueError, match="meter"):
        make_opponent("repl:test", client=Client())


@pytest.mark.parametrize("choices", [[], [NS(message=None)]])
def test_empty_message_is_technical_and_preserves_cost(choices):
    with bot() as agent:
        agent.client.create = lambda **kw: NS(choices=choices, usage=NS(prompt_tokens=-1, completion_tokens="bad",
                                                                      cost="0.003"))
        with pytest.raises(ValueError, match="no choice message"):
            agent.step(Game())
        assert agent.actual_prompt_tokens == agent.actual_completion_tokens == agent.consecutive_malformed == 0
        assert agent.actual_cost == .003


def test_parent_rejection_refunded():
    with bot() as agent:
        def reject(**kwargs):
            exc = RuntimeError()
            exc.status_code = 401
            raise exc
        agent.client.create = reject
        with pytest.raises(RuntimeError):
            agent.step(Game())
        assert agent.meter.cost == agent.meter.actual_cost == 0


def test_scenario_bounds_and_rebinding_recovery():
    game = Game()
    scenario = {"mvm": {"slice_ticks": 20, "allowed_commands": ["build"],
                        "excluded_buildings": ["hunters_post"]}}
    with bot("last_turn_results = None; submit_turn([dict(cmd='build', building='hovel', x=1, y=1)]*3)",
             "submit_turn([dict(cmd='build', building='hunters_post', x=1, y=1)])",
             "submit_turn([dict(cmd='recruit', unit='archer', count=1)])",
             "assert LAST_TURN_RESULTS == []; submit_turn([])", scenario=scenario) as agent:
        agent.step(game)
        assert not game.orders and agent.request_count == 4 and agent.consecutive_malformed == 0


def test_site_search_respects_cpu_rat_exclusions_and_siege():
    from unittest.mock import Mock

    scenario = json.loads((Path(__file__).parents[1] / "bridge/scenarios/cpu-rat.json").read_text())
    scenario["allowed_buildings"] = ["hovel", "hunters_post"]
    with bot(scenario=scenario) as agent:
        agent.game = Mock()
        with pytest.raises(ValueError, match="unavailable"):
            agent._sites("hunters_post")
        agent.game.find_sites.assert_not_called()
        agent._sites("catapult")
        agent.game.find_sites.assert_called_once_with(building="catapult", limit=5)


@pytest.mark.parametrize("player,digest", [
    (1, "7a2cea6e19bf014ccbc3ced61531fcc9308f6ba507f29e74a7b9993d6f6eecb4"),
    (2, "b2ab862f1b24483bc70854ebc311fbeffbb8542fbd2198fc9872410aa96b80ff"),
])
def test_pvp_repl_reads_and_conversion(player, digest):
    scenario = json.loads((Path(__file__).parents[1] / "bridge/scenarios/pvp-ltn-fast.json").read_text())
    game = Game()
    game.nearest_legal_point = lambda x, y: {"x": x - 2, "y": y + 2}
    game.attack = lambda **args: {"queued": True, "queue_order": 0}
    with bot("""assert nearest_legal_point(200,205) == {'x':198,'y':207}
submit_turn([dict(cmd='attack', unit_ids=[1], target_id=3)])""",
             """item, = LAST_TURN_RESULTS
assert item['converted_to_move'] and item['result']['queued'] == 'move'
submit_turn([])""", player=player, scenario=scenario) as agent:
        assert agent.prompt_hash == digest
        agent.step(game)
        agent.resolved({"results": [{"cmd": "attack", "ok": True, "converted_to_move": True,
                                     "result": {"queued": "move", "converted_to_move": True}}]})
        agent.step(game)
        assert agent.request_count == 2 and agent.consecutive_malformed == 0
