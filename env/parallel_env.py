"""PettingZoo interface to the lockstep bridge."""
import json
import logging
import random
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
from pathlib import Path

from crusader import CrusaderError
from gymnasium import spaces
from pettingzoo import ParallelEnv

from bridge.commands import coerce_tool_call

from .container import BridgeContainer
from .rewards import RewardShaper, terminal_reward

# Stable, bounded economy actions; zero always passes.
ACTIONS = [None] + [("set_tax", {"level": level}) for level in range(-3, 9)]


def _close_pending_client(game):
    """Report socket cleanup failures without replacing the reset exception."""
    try:
        game.close()
    except OSError as exc:
        logging.getLogger(__name__).warning("Client close failed during reset rollback: %s", exc)


class CrusaderParallelEnv(ParallelEnv):
    metadata = {"name": "crusader_v0", "is_parallelizable": True}
    possible_agents = ["seat_1", "seat_2"]
    def __init__(self, scenarios=None, swap_seats=False, shaping=False, zero_one=False, container=None, container_factory=BridgeContainer, max_cycles=None):
        self.scenarios = list(scenarios or ["pvp-ltn-fast"])
        if not self.scenarios: raise ValueError("scenarios cannot be empty")
        self.swap_seats, self.shaping, self.zero_one = swap_seats, shaping, zero_one
        self.container, self.container_factory, self.max_cycles = container, container_factory, max_cycles
        self.agents = []
        self._started = False
        self.games = {}
        self._rng = random.Random()
        self._turn_pool = None
        # Spaces carry RNG state across resets, but must not keep discarded envs alive.
        self._action_spaces = {}
        self._observation_spaces = {}

    def action_space(self, agent):
        if agent not in self._action_spaces:
            self._action_spaces[agent] = spaces.Discrete(len(ACTIONS))
        return self._action_spaces[agent]

    def observation_space(self, agent):
        if agent not in self._observation_spaces:
            self._observation_spaces[agent] = spaces.Text(
                max_length=10000000, charset=''.join(chr(i) for i in range(32, 127))
            )
        return self._observation_spaces[agent]

    def _obs(self, game): return json.dumps(game.state(), ensure_ascii=True, separators=(',', ':'))

    def _shutdown_turn_pool(self):
        if self._turn_pool is not None:
            self._turn_pool.shutdown()
            self._turn_pool = None

    def reset(self, seed=None, options=None):
        self._shutdown_turn_pool()
        if seed is not None: self._rng.seed(seed)
        scenario = self._rng.choice(self.scenarios)
        game_seed = seed if seed is not None else self._rng.randrange(2**31)
        scenario_file = Path(__file__).resolve().parent.parent / 'bridge' / 'scenarios' / (scenario + '.json')
        ai = json.loads(scenario_file.read_text()).get('ai_seat') == 2
        swap = self.swap_seats and not ai and bool(self._rng.getrandbits(1))
        self.seats = {'seat_1': 2 if swap else 1, 'seat_2': 1 if swap else 2}
        if self.container is None: self.container = self.container_factory(scenario=scenario, seed=game_seed)
        self._close_episode(close_container=False)
        agents = ['seat_1'] if ai else self.possible_agents[:]
        if not self._started:
            self.container.start(); self._started = True
            if (not getattr(self.container, 'owned', False)
                    or getattr(self.container, 'scenario', scenario) != scenario
                    or getattr(self.container, 'seed', game_seed) != game_seed):
                self.container.reset(scenario=scenario, seed=game_seed)
        else:
            try: self.container.reset(scenario=scenario, seed=game_seed)
            except Exception:
                # If replacement fails, the next reset must take the cold-start path.
                self._started = False
                self.container.close()
                self.container = None
                self.container = self.container_factory(scenario=scenario, seed=game_seed)
                self.container.start()
                self._started = True
        # Keep ownership local until every seat has an initial observation.
        with ExitStack() as pending:
            games = {}
            for agent in agents:
                game = self.container.client(self.seats[agent])
                pending.callback(_close_pending_client, game)
                games[agent] = game
            observations = {a: self._obs(g) for a, g in games.items()}
            self.shapers = {a: RewardShaper() for a in agents}
            self.games = games
            pending.pop_all()
        self.cycles = 0
        self.agents = agents
        return observations, {a: {'scenario': scenario, 'seat': self.seats[a]} for a in self.agents}
    def step(self, actions):
        if set(actions) != set(self.agents): raise ValueError('actions must cover active agents')
        if any(not self.action_space(a).contains(v) for a, v in actions.items()): raise ValueError('invalid action')
        orders = {}
        for agent, value in actions.items():
            action = ACTIONS[int(value)]
            orders[agent] = [] if action is None else [{"name": action[0], "arguments": action[1]}]
        return self.step_orders(orders)

    def step_orders(self, orders_by_agent):
        try:
            return self._step_orders(orders_by_agent)
        except BaseException:
            # Wait for any pending submission before the caller can retry or reset.
            self._shutdown_turn_pool()
            raise

    def _step_orders(self, orders_by_agent):
        agents = self.agents[:]
        if set(orders_by_agent) != set(agents): raise ValueError('orders must cover active agents')
        refusals = {a: [] for a in agents}
        read_results = {a: [] for a in agents}
        read_commands = {"find_sites", "look", "ascii_map", "report", "building_info", "events"}
        for a in agents:
            for order in orders_by_agent[a]:
                name = order.get('name', order.get('cmd')) if isinstance(order, dict) else None
                arguments = order.get('arguments', order.get('args', {})) if isinstance(order, dict) else None
                if not isinstance(name, str) or not isinstance(arguments, dict):
                    refusals[a].append({'name': name, 'status': 400, 'stage': 'parse',
                                        'message': 'order needs a command name and an arguments object'})
                    continue
                if name == 'end_turn':
                    refusals[a].append({'name': name, 'status': 400, 'stage': 'submit',
                                        'message': 'end_turn is managed by the environment'})
                    continue
                try:
                    name, arguments = coerce_tool_call(name, arguments)
                    value = self.games[a]._call(name, **arguments)
                    if name in read_commands and value is not None:
                        read_results[a].append({"name": name, "result": value})
                except CrusaderError as exc:
                    if exc.status != 400:
                        raise
                    refusals[a].append({'name': name, 'status': exc.status, 'stage': exc.stage,
                                        'message': str(exc), 'raw_body': exc.raw_body})
        if len(agents) == 1:
            agent = agents[0]
            result = {agent: self.games[agent].end_turn()}
        else:
            # In PvP the bridge waits for both submissions before returning either result.
            if self._turn_pool is None:
                self._turn_pool = ThreadPoolExecutor(max_workers=len(agents))
            futures = {a: self._turn_pool.submit(self.games[a].end_turn) for a in agents}
            result = {a: f.result() for a, f in futures.items()}
        self.cycles += 1
        observations = {a: self._obs(self.games[a]) for a in agents}
        outcomes = {a: result[a].get('match_over') for a in agents}
        terms = {a: bool(outcomes[a]) for a in agents}
        truncs = {a: bool(self.max_cycles and self.cycles >= self.max_cycles and not terms[a]) for a in agents}
        # Both shapers read the same pair of observations from opposite perspectives.
        states = {a: json.loads(obs) for a, obs in observations.items()} if self.shaping else {}
        rewards, infos = {}, {}
        for a in agents:
            other = next((b for b in agents if b != a), None)
            shaped = self.shapers[a].step(
                states[a], terms[a] or truncs[a], player=self.seats[a],
                opponent_state=states[other] if other else None,
                opponent_player=self.seats[other] if other else None,
            ) if self.shaping else 0.0
            rewards[a] = terminal_reward(outcomes[a], self.seats[a], self.zero_one) + shaped
            infos[a] = dict(result[a], shaped_reward=shaped, refusals=refusals[a], read_results=read_results[a])
        if all(terms[a] or truncs[a] for a in agents):
            self.agents = []
            self._shutdown_turn_pool()
        return observations, rewards, terms, truncs, infos

    def _close_episode(self, *, close_container):
        # Detach old seats before closing so a retry never revisits stale clients.
        resources = list(self.games.values())
        self.games = {}
        self.agents = []
        if close_container:
            self._started = False
            if self.container:
                resources.append(self.container)

        first_error = None
        for resource in resources:
            try:
                resource.close()
            except Exception as exc:
                if first_error is None:
                    first_error = exc
        if first_error is not None:
            raise first_error

    def close(self):
        self._shutdown_turn_pool()
        self._close_episode(close_container=True)
