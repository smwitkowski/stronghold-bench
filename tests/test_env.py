import gc
import json
import weakref

from pettingzoo.test import parallel_api_test
from env.parallel_env import CrusaderParallelEnv
from env.rewards import RewardShaper, terminal_reward
from env.opponents import make_opponent

class MockGame:
    def __init__(self, container, seat): self.container, self.seat = container, seat
    def state(self): return {'player': self.seat, 'gold': 100, 'units': [], 'buildings': [], 'idle_peasants': 0}
    def end_turn(self): return {'slice': 1, 'events': [], 'results': [], 'match_over': {'winner': 1}}
    def _call(self, name, **kwargs): return {}
    def find_sites(self, *args, **kwargs): return []
    def set_tax(self, level): return {}
    def close(self): pass
class MockContainer:
    def __init__(self, scenario='pvp-ltn-fast', seed=1): self.scenario, self.resets = scenario, []
    def start(self): return self
    def reset(self, scenario=None, seed=None): self.resets.append((scenario, seed))
    def client(self, seat): return MockGame(self, seat)
    def close(self): pass

def test_parallel_api():
    env = CrusaderParallelEnv(container=MockContainer())
    parallel_api_test(env, num_cycles=5)
    env.close()

def test_spaces_are_stable_across_resets_and_isolated_per_env_and_seat():
    env = CrusaderParallelEnv(container=MockContainer())
    other = CrusaderParallelEnv(container=MockContainer())
    env.reset(seed=1)
    action = env.action_space('seat_1')
    observation = env.observation_space('seat_1')
    env.reset(seed=2)
    assert env.action_space('seat_1') is action
    assert env.observation_space('seat_1') is observation
    assert env.action_space('seat_2') is not action
    assert env.observation_space('seat_2') is not observation
    assert other.action_space('seat_1') is not action
    assert other.observation_space('seat_1') is not observation
    env.close()
    other.close()


def test_space_lookups_do_not_retain_closed_environment():
    env = CrusaderParallelEnv(container=MockContainer())
    env.reset(seed=1)
    env.action_space('seat_1')
    env.observation_space('seat_1')
    env.close()
    ref = weakref.ref(env)
    del env
    gc.collect()
    assert ref() is None


def test_determinism_and_warm_reset():
    container = MockContainer()
    env = CrusaderParallelEnv(scenarios=['pvp-ltn-fast', 'pvp-inches-apart'], swap_seats=True, container=container)
    _, first = env.reset(seed=23)
    _, second = env.reset(seed=23)
    assert first == second
    assert env.container is container and len(container.resets) >= 1
    env.close()

def test_rewards_telescope():
    shaper = RewardShaper()
    total = sum([shaper.step({'gold': 500}), shaper.step({'gold': 200}), shaper.step({}, terminal=True)])
    assert abs(total) < 1e-12
    assert terminal_reward({'winner': 1}, 1) == 1
    assert terminal_reward({'winner': 1}, 2) == -1
    assert terminal_reward({'winner': None}, 2, True) == .5

def test_bots():
    for name in ['nop', 'rush', 'castle', 'hybrid']:
        make_opponent(name).step(MockGame(None, 2))


import asyncio
from contextlib import asynccontextmanager
from types import SimpleNamespace

import verifiers.v1 as vf
from env.verifiers_env import (CrusaderTaskset, CrusaderTasksetConfig, CrusaderSingleEnv,
    CrusaderSingleEnvConfig, CrusaderMatchEnv, CrusaderMatchEnvConfig, _orders, run_local_rollout)


class Trace:
    def __init__(self): self.rewards, self.info = {}, {}
    def record_reward(self, name, value, weight=1): self.rewards[name] = value

class Agent:
    def __init__(self): self.trace, self.feedback = Trace(), []
    @asynccontextmanager
    async def interaction(self, task):
        yield self
    async def turn(self, message):
        self.feedback.append(message)
        return SimpleNamespace(last_reply='[{"cmd":"set_tax","args":{"level":1}}]', messages=[], terminated=False)

class Backend:
    def __init__(self, task, opponent):
        self.agents = ['seat_1'] if opponent == 'cpu' else ['seat_1', 'seat_2']
        self.closed = False
        self.orders = []
    def reset(self, seed):
        return {s: 'x' * 50000 for s in self.agents}, {s: {} for s in self.agents}
    def step_orders(self, orders):
        self.orders.append(orders)
        return ({s: 'done' for s in self.agents}, {s: 1 if s == 'seat_1' else -1 for s in self.agents},
                {s: True for s in self.agents}, {s: False for s in self.agents},
                {s: {'shaped_reward': 0.25} for s in self.agents})
    def close(self): self.closed = True

def test_taskset_and_framework_loading():
    config = CrusaderTasksetConfig(scenarios=['cpu-rat', 'pvp-ltn-fast'], seed=7)
    tasks = list(CrusaderTaskset(config).take(3))
    assert [(t.data.scenario, t.data.seed) for t in tasks] == [('cpu-rat',7), ('pvp-ltn-fast',8), ('cpu-rat',9)]
    assert isinstance(CrusaderSingleEnv(CrusaderSingleEnvConfig()), vf.Env)

def test_single_and_match_interactions():
    task = next(iter(CrusaderTaskset(CrusaderTasksetConfig())))
    for env, agents in [(CrusaderSingleEnv(CrusaderSingleEnvConfig()), SimpleNamespace(player=Agent())),
                        (CrusaderMatchEnv(CrusaderMatchEnvConfig()), SimpleNamespace(seat_1=Agent(), seat_2=Agent()))]:
        created = []
        def factory(task, opponent):
            backend = Backend(task, opponent); created.append(backend); return backend
        env.backend_factory = factory
        asyncio.run(env.run(task, agents))
        agent = getattr(agents, 'player', None) or agents.seat_1
        assert 'x' * 50000 in agent.feedback[0]
        assert agent.trace.rewards == {'game_reward': .75, 'shaped_reward': .25}
        assert created[0].closed and created[0].orders[0]['seat_1'][0]['cmd'] == 'set_tax'
        if hasattr(agents, 'seat_2'):
            assert agents.seat_2.trace.rewards['game_reward'] == -1.25

def test_orders_tool_call_and_local_rollout():
    message = {'tool_calls': [{'function': {'name':'set_tax', 'arguments':'{"level":1}'}}]}
    assert _orders(SimpleNamespace(messages=[message], last_reply='')) == [{'cmd':'set_tax', 'args':{'level':1}}]
    backends = []

    def factory(task, opponent):
        assert (task.data.scenario, task.data.seed, opponent) == ('cpu-rat', 7, 'cpu')
        backend = Backend(task, opponent)
        backends.append(backend)
        return backend

    trace = asyncio.run(run_local_rollout(seed=7, backend_factory=factory))
    assert trace.rewards == {'game_reward': .75, 'shaped_reward': .25}
    assert trace.info == {'game_info': {'shaped_reward': .25}}
    assert backends[0].orders == [{'seat_1': []}]
    assert backends[0].closed

import pytest


def test_shaping_is_symmetric_for_two_seats():
    a, b = RewardShaper(), RewardShaper()
    one = {"gold": 900, "units": [{"owner": 1, "type": "archer"}]}
    two = {"gold": 100, "units": [{"owner": 2, "type": "archer"}]}
    left = a.step(one, player=1, opponent_state=two, opponent_player=2)
    right = b.step(two, player=2, opponent_state=one, opponent_player=1)
    assert left == pytest.approx(-right)
    assert left + a.step(one, terminal=True, player=1) == pytest.approx(0)


def test_client_factory_without_docker(monkeypatch):
    from env.container import BridgeContainer
    import env.container as container_module
    def forbid(*args, **kwargs):
        raise AssertionError("Docker must not run for injected clients")
    monkeypatch.setattr(container_module.subprocess, "run", forbid)
    calls = []
    def factory(url, token):
        calls.append((url, token))
        return MockGame(None, 1)
    with BridgeContainer(client_factory=factory) as container:
        container.client(1)
    assert calls[0][0] == "http://mock"


def test_reset_closes_old_clients():
    class ClosingGame(MockGame):
        def close(self): self.closed = True
    class ClosingContainer(MockContainer):
        def client(self, seat):
            game = ClosingGame(self, seat)
            game.closed = False
            return game
    env = CrusaderParallelEnv(container=ClosingContainer())
    env.reset(seed=1)
    old_games = list(env.games.values())
    env.reset(seed=2)
    assert all(game.closed for game in old_games)
    env.close()


def test_warm_reset_failure_restarts():
    class BrokenContainer(MockContainer):
        def __init__(self):
            super().__init__()
            self.calls = 0
            self.closed = False
        def reset(self, scenario=None, seed=None):
            self.calls += 1
            if self.calls > 1:
                raise RuntimeError("reset failed")
        def close(self): self.closed = True
    broken = BrokenContainer()
    env = CrusaderParallelEnv(container=broken, container_factory=MockContainer)
    env.reset(seed=1)
    env.reset(seed=2)
    assert broken.closed and env.container is not broken
    env.close()


@pytest.mark.parametrize("status", [401, 403, 429])
def test_llm_upstream_status_is_not_masked(status):
    from env.opponents import LLMOpponent
    class ProviderError(Exception):
        def __init__(self): self.status_code = status
    class Completions:
        def __init__(self): self.calls = 0
        def create(self, **kwargs):
            self.calls += 1
            raise ProviderError()
    completions = Completions()
    client = SimpleNamespace(chat=SimpleNamespace(completions=completions))
    bot = LLMOpponent("example", client=client)
    with pytest.raises(ProviderError) as error:
        bot.step(SimpleNamespace(state=lambda: {}))
    assert error.value.status_code == status and completions.calls == 1


import asyncio
from contextlib import asynccontextmanager
from types import SimpleNamespace

import pytest
from pydantic import ValidationError
from env.verifiers_env import (CrusaderTaskset, CrusaderTasksetConfig, CrusaderSingleEnvConfig,
    CrusaderMatchEnvConfig, CrusaderMatchEnv, CrusaderSingleEnv)


def test_compatible_default_and_explicit_pools():
    for config, prefix in [(CrusaderSingleEnvConfig(), "cpu-"),
                           (CrusaderSingleEnvConfig(opponent="nop"), "pvp-"),
                           (CrusaderMatchEnvConfig(), "pvp-")]:
        tasks = list(CrusaderTaskset(config.taskset).take(8))
        assert all(t.data.scenario.startswith(prefix) for t in tasks)
    assert CrusaderSingleEnvConfig(taskset=CrusaderTasksetConfig(scenarios=["cpu-rat"]))
    assert CrusaderMatchEnvConfig(taskset=CrusaderTasksetConfig(scenarios=["pvp-ltn-std"]))
    with pytest.raises(ValidationError):
        CrusaderMatchEnvConfig(taskset=CrusaderTasksetConfig(scenarios=["cpu-rat"]))
    with pytest.raises(ValidationError):
        CrusaderSingleEnvConfig(taskset=CrusaderTasksetConfig(scenarios=["pvp-ltn-fast"]))

class ForfeitTrace:
    def __init__(self): self.rewards, self.info = {}, {}
    def record_reward(self, name, value, weight): self.rewards[name] = value

class ForfeitAgent:
    def __init__(self, quits): self.trace, self.quits, self.count = ForfeitTrace(), quits, 0
    @asynccontextmanager
    async def interaction(self, task): yield self
    async def turn(self, message):
        self.count += 1
        return SimpleNamespace(terminated=self.quits and self.count == 2, last_reply="[]", messages=[])

class ForfeitBackend:
    def __init__(self, task, opponent):
        self.agents = ["seat_1"] if opponent == "cpu" else ["seat_1", "seat_2"]
        self.shapers = {s: SimpleNamespace(previous=0.0) for s in self.agents}
    def reset(self, seed): return {s: "{}" for s in self.agents}, {s: {} for s in self.agents}
    def step_orders(self, orders):
        deltas = {s: .2 if s == "seat_1" else -.2 for s in self.agents}
        for s in self.agents: self.shapers[s].previous = deltas[s]
        return ({s: "{}" for s in self.agents}, deltas, {s: False for s in self.agents},
                {s: False for s in self.agents}, {s: {"shaped_reward": deltas[s]} for s in self.agents})
    def close(self): pass

@pytest.mark.parametrize("single", [False, True])
def test_early_forfeit_closes_shaping(single):
    cfg = CrusaderSingleEnvConfig(shaping=True) if single else CrusaderMatchEnvConfig(shaping=True)
    env = CrusaderSingleEnv(cfg) if single else CrusaderMatchEnv(cfg)
    env.backend_factory = ForfeitBackend
    a, b = ForfeitAgent(True), ForfeitAgent(False)
    agents = SimpleNamespace(player=a) if single else SimpleNamespace(seat_1=a, seat_2=b)
    task = next(iter(CrusaderTaskset(cfg.taskset)))
    asyncio.run(env.run(task, agents))
    assert a.trace.rewards == {"game_reward": -1.0, "shaped_reward": 0.0}
    assert a.trace.info["game_info"]["termination"] == "forfeit"
    if not single:
        assert b.trace.rewards == {"game_reward": 1.0, "shaped_reward": 0.0}


import pytest
from env.parallel_env import CrusaderParallelEnv
from env.rewards import potential
from crusader import CrusaderError

class CoreTestGame(MockGame):
    def _call(self, name, **kwargs):
        self.container.calls.append((self.seat, name, kwargs))
        if name == "bad": raise CrusaderError("bad order", status=400, stage="submit", raw_body="detail")
        if name == "broken": raise CrusaderError("server", status=500)

class CoreTestContainer(MockContainer):
    def __init__(self):
        super().__init__(); self.calls = []
    def client(self, seat): return CoreTestGame(self, seat)

def test_actions_and_refusals():
    c = CoreTestContainer(); env = CrusaderParallelEnv(container=c); env.reset(seed=1)
    _, _, _, _, infos = env.step({"seat_1": 1, "seat_2": 2})
    assert c.calls == [(1, "set_tax", {"level": -3}), (2, "set_tax", {"level": -2})]
    env.reset(seed=1); c.calls.clear()
    _, _, _, _, infos = env.step_orders({"seat_1": [{"name":"bad"}, {"name":"end_turn"}, {"name":"set_tax", "arguments":{"level":1}}], "seat_2": []})
    assert [x["name"] for x in infos["seat_1"]["refusals"]] == ["bad", "end_turn"]
    assert infos["seat_1"]["refusals"][0]["raw_body"] == "detail"
    assert c.calls[-1][1] == "set_tax"
    env.reset(seed=1)
    with pytest.raises(CrusaderError): env.step_orders({"seat_1": [{"name":"broken"}], "seat_2": []})
    env.close()

def test_summary_potential_preserves_signal():
    units = [{"owner":1,"type":"lord","health":50}] + [{"owner":1,"type":"archer"} for _ in range(100)]
    from bridge.view import redact_state, Camera
    camera = Camera({(0, 0): (0, 0)}, {(0, 0): (0, 0)}, (0, 0))
    def redact(items):
        return redact_state({"units": items, "lord_alive": True}, 1, camera, [], [], {}, set())
    ordinary, summary = redact(units[:-1]), redact(units)
    assert ordinary["units"] and not summary["units"] and summary["unit_count"] == 101
    assert potential(ordinary, 1) == pytest.approx(potential(summary, 1))


def test_invalid_order_shapes_are_feedback():
    from env.verifiers_env import _orders
    segment = SimpleNamespace(messages=[{"tool_calls": [{"function": {"name": "set_tax", "arguments": "{"}}]}], last_reply="")
    parsed = _orders(segment)
    assert parsed == [{"cmd": "set_tax", "args": "{"}]
    env = CrusaderParallelEnv(container=MockContainer())
    env.reset(seed=1)
    _, _, _, _, info = env.step_orders({"seat_1": parsed, "seat_2": []})
    assert info["seat_1"]["refusals"][0]["stage"] == "parse"
    env.close()


def test_potential_uses_health_ratio_when_observable():
    from env.rewards import potential
    state = {"lord_alive": True, "units": [{"owner": 1, "type": "lord", "hp": 25, "max_hp": 100}]}
    assert potential(state, 1) == pytest.approx(0.025)
