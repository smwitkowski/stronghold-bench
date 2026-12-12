"""Prime verifiers v1 environments backed by the lockstep game environment."""
from __future__ import annotations

import asyncio
import itertools
import json
import logging
from collections.abc import Awaitable, Callable
from contextlib import AsyncExitStack, asynccontextmanager
from pathlib import Path
from types import SimpleNamespace

import verifiers.v1 as vf
from pydantic import Field, model_validator

from bridge.commands import GAME_REFERENCE

_SCENARIO_DIR = Path(__file__).resolve().parent.parent / "bridge" / "scenarios"
_JSON_ORDERS_SYSTEM_PROMPT = (
    GAME_REFERENCE + '\n\nPlay Stronghold. Reply with JSON orders: '
    '[{"cmd": "set_tax", "args": {"level": 1}}]. Use [] to pass.'
)


def discover_scenarios():
    """Return sorted scenario names from bridge/scenarios/*.json."""
    if not _SCENARIO_DIR.is_dir():
        return ()
    return tuple(sorted(p.stem for p in _SCENARIO_DIR.glob("*.json")))


SCENARIOS = discover_scenarios() or (
    "cpu-rat", "cpu-snake", "cpu-pig", "cpu-saladin", "cpu-wolf", "cpu-caliph",
    "pvp-ltn-fast", "pvp-ltn-std", "pvp-inches-apart",
)

CPU_SCENARIOS = tuple(name for name in SCENARIOS if json.loads((_SCENARIO_DIR / f"{name}.json").read_text()).get("ai_seat") == 2)
PVP_SCENARIOS = tuple(name for name in SCENARIOS if name not in CPU_SCENARIOS)


def _validate_scenarios(taskset, cpu):
    for scenario in taskset.scenarios:
        path = Path(__file__).resolve().parent.parent / "bridge" / "scenarios" / f"{scenario}.json"
        if not path.is_file() or (json.loads(path.read_text()).get("ai_seat") == 2) != cpu:
            raise ValueError(f"scenario {scenario!r} is incompatible with this environment")
    if not taskset.scenarios:
        raise ValueError("scenarios must not be empty")


class CrusaderTaskData(vf.TaskData):
    scenario: str
    seed: int


class CrusaderTask(vf.Task[CrusaderTaskData, vf.State, vf.TaskConfig]):
    pass


class CrusaderTasksetConfig(vf.TasksetConfig):
    id: str = "env"
    scenarios: list[str] = Field(default_factory=lambda: list(SCENARIOS))
    seed: int = 0


class CrusaderTaskset(vf.Taskset[CrusaderTask, CrusaderTasksetConfig]):
    INFINITE = True

    def load(self):
        if not self.config.scenarios:
            raise ValueError("scenarios must not be empty")
        for i in itertools.count():
            scenario = self.config.scenarios[i % len(self.config.scenarios)]
            seed = self.config.seed + i
            yield CrusaderTask(CrusaderTaskData(name=f"{scenario}#{seed}", scenario=scenario, seed=seed,
                system_prompt=_JSON_ORDERS_SYSTEM_PROMPT), self.config.task)


class CrusaderSingleEnvConfig(vf.EnvConfig):
    taskset: CrusaderTasksetConfig = Field(default_factory=lambda: CrusaderTasksetConfig(scenarios=list(CPU_SCENARIOS)))
    player: vf.AgentConfig = vf.AgentConfig()
    opponent: str = "cpu"
    max_slices: int = Field(100, ge=1)
    shaping: bool = False

    @model_validator(mode="before")
    @classmethod
    def opponent_default(cls, data):
        if isinstance(data, dict) and "taskset" not in data and data.get("opponent", "cpu") != "cpu":
            data = {**data, "taskset": {"scenarios": list(PVP_SCENARIOS)}}
        return data

    @model_validator(mode="after")
    def compatible_scenarios(self):
        _validate_scenarios(self.taskset, self.opponent == "cpu")
        return self


class CrusaderMatchEnvConfig(vf.EnvConfig):
    taskset: CrusaderTasksetConfig = Field(default_factory=lambda: CrusaderTasksetConfig(scenarios=list(PVP_SCENARIOS)))
    seat_1: vf.AgentConfig = vf.AgentConfig()
    seat_2: vf.AgentConfig = vf.AgentConfig()
    max_slices: int = Field(100, ge=1)
    shaping: bool = False

    @model_validator(mode="after")
    def compatible_scenarios(self):
        _validate_scenarios(self.taskset, False)
        return self


def _orders(segment):
    """Accept JSON orders or OpenAI-style function calls, never execute arbitrary attributes."""
    calls = []
    for message in getattr(segment, "messages", []):
        tool_calls = message.get("tool_calls", []) if isinstance(message, dict) else getattr(message, "tool_calls", [])
        for call in tool_calls or []:
            call = call if isinstance(call, dict) else call.model_dump()
            function = call.get("function", call)
            args = function.get("arguments", {})
            if isinstance(args, str):
                try:
                    args = json.loads(args)
                except ValueError:
                    pass  # The backend reports a parse refusal in the next observation.
            calls.append({"cmd": function.get("name"), "args": args})
    if calls:
        return calls
    text = segment.last_reply.strip()
    try:
        data = json.loads(text)
    except (ValueError, TypeError):
        return []
    if isinstance(data, dict):
        data = data.get("orders", [data])
    if not isinstance(data, list):
        return []
    return [item for item in data if isinstance(item, dict) and isinstance(item.get("cmd"), str)]


def _feedback(observation, info=None):
    return json.dumps({"observation": observation, "feedback": info or {}, "instruction": "Return JSON orders or [] to pass."}, separators=(",", ":"), default=str)


async def _collect_turns(interactions, observations, infos):
    turns = []
    try:
        for seat, interaction in interactions.items():
            message = _feedback(observations[seat], infos.get(seat))
            turns.append(asyncio.ensure_future(interaction.turn(message)))
        return await asyncio.gather(*turns)
    except BaseException:
        # gather propagates the first failure while peers can still be using their interactions.
        for turn in turns:
            turn.cancel()
        await asyncio.gather(*turns, return_exceptions=True)
        raise


class _CrusaderEnv:
    # Replace in offline tests to inject an in-memory bridge.
    backend_factory = None

    def _backend(self, task, opponent=None):
        if self.backend_factory is not None:
            return self.backend_factory(task, opponent)
        from .parallel_env import CrusaderParallelEnv
        kwargs = {"scenarios": [task.data.scenario], "shaping": self.config.shaping,
                  "max_cycles": self.config.max_slices}
        return CrusaderParallelEnv(**kwargs)

    async def _play(self, task, participants, opponent=None):
        backend = self._backend(task, opponent)
        try:
            observations, infos = await asyncio.to_thread(backend.reset, seed=task.data.seed)
            bot = None
            if opponent is not None:
                if opponent == "cpu" and "seat_2" in backend.agents:
                    raise ValueError("cpu opponent requires a CPU scenario")
                if opponent != "cpu":
                    if "seat_2" not in backend.agents:
                        raise ValueError("scripted or LLM opponent requires a PvP scenario")
                    from .opponents import make_opponent
                    bot = make_opponent(opponent)
            elif set(backend.agents) != {"seat_1", "seat_2"}:
                raise ValueError("match environment requires a PvP scenario")
            async with AsyncExitStack() as stack:
                interactions = {seat: await stack.enter_async_context(agent.interaction(task)) for seat, agent in participants.items()}
                totals = {seat: 0.0 for seat in participants}
                shaped = {seat: 0.0 for seat in participants}
                for _ in range(self.config.max_slices):
                    seats = list(interactions)
                    segments = await _collect_turns(interactions, observations, infos)
                    terminated = [seat for seat, segment in zip(seats, segments) if segment.terminated]
                    if terminated:
                        # A single quitter forfeits; simultaneous quits are a draw.
                        for seat in seats:
                            totals[seat] += 0.0 if len(terminated) == len(seats) and len(seats) > 1 else (-1.0 if seat in terminated else 1.0)
                            if self.config.shaping:
                                shaper = backend.shapers[seat]
                                shaped[seat] -= shaper.previous
                                shaper.previous = 0.0
                            infos[seat] = {**infos.get(seat, {}), "termination": "forfeit", "forfeited_seats": terminated}
                        break
                    orders = {seat: _orders(segment) for seat, segment in zip(seats, segments)}
                    if bot is not None:
                        await asyncio.to_thread(bot.step, backend.games["seat_2"])
                        orders["seat_2"] = []
                    observations, rewards, terms, truncs, infos = await asyncio.to_thread(backend.step_orders, orders)
                    if bot is not None:
                        bot.resolved(infos["seat_2"])
                    for seat in seats:
                        delta = float(infos.get(seat, {}).get("shaped_reward", 0.0))
                        totals[seat] += float(rewards.get(seat, 0.0)) - delta
                        shaped[seat] += delta
                    if all(terms.get(s, False) or truncs.get(s, False) for s in seats):
                        break
                for seat, interaction in interactions.items():
                    interaction.trace.record_reward("game_reward", totals[seat], 1.0)
                    interaction.trace.record_reward("shaped_reward", shaped[seat], 1.0)
                    interaction.trace.info["game_info"] = infos.get(seat, {})
        except BaseException:
            try:
                await asyncio.to_thread(backend.close)
            except OSError as exc:
                logging.getLogger(__name__).warning("Failed to close backend after match failure: %s", exc)
            raise
        else:
            await asyncio.to_thread(backend.close)


class CrusaderSingleEnv(_CrusaderEnv, vf.Env[CrusaderSingleEnvConfig]):
    async def run(self, task, agents):
        await self._play(task, {"seat_1": agents.player}, self.config.opponent)


class CrusaderMatchEnv(_CrusaderEnv, vf.Env[CrusaderMatchEnvConfig]):
    async def run(self, task, agents):
        await self._play(task, {"seat_1": agents.seat_1, "seat_2": agents.seat_2})


class _RolloutTrace:
    def __init__(self):
        self.rewards: dict[str, float] = {}
        self.info: dict[str, object] = {}

    def record_reward(self, name: str, value: float, weight: float = 1.0) -> None:
        self.rewards[name] = value


class _RolloutAgent:
    """Adapt a local text policy to the Verifiers interaction interface."""

    def __init__(self, reply: Callable[[str], Awaitable[str]]):
        self.reply = reply

    @asynccontextmanager
    async def interaction(self, task):
        self.trace = _RolloutTrace()
        yield self

    async def turn(self, message: str) -> SimpleNamespace:
        return SimpleNamespace(terminated=False, last_reply=await self.reply(message), messages=[])


async def run_local_rollout(scenario="cpu-rat", seed=0, max_slices=5, *, backend_factory=None):
    """Run a zero-cost policy through the same interaction-driven single environment."""
    async def pass_turn(_message: str) -> str:
        return "[]"

    config = CrusaderSingleEnvConfig(max_slices=max_slices)
    env = CrusaderSingleEnv(config)
    if backend_factory is not None:
        env.backend_factory = backend_factory
    agent = _RolloutAgent(pass_turn)
    task = CrusaderTask(CrusaderTaskData(scenario=scenario, seed=seed))
    await env.run(task, SimpleNamespace(player=agent))
    return agent.trace
