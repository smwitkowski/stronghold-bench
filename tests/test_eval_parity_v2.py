import json
from types import SimpleNamespace

from bridge.commands import GAME_REFERENCE
from env.opponents import LLMOpponent, default_system_prompt
from env.parallel_env import CrusaderParallelEnv
from env.verifiers_env import CrusaderTaskset, CrusaderTasksetConfig, _feedback


def test_prompt_and_resolved():
    prompt = default_system_prompt(2, 4)
    assert prompt.startswith(GAME_REFERENCE)
    assert "Player 2" in prompt and "4 tool-call rounds" in prompt
    assert all(term not in prompt.lower() for term in ("fastest", "best", "recommended", "always call find_sites"))
    bot = LLMOpponent("test", client=object())
    results = [{"cmd": "attack", "converted_to_move": True, "result": {"queued": "move"}}]
    bot.resolved({"results": results, "alert": "danger", "ticks_run": 5})
    assert (bot._last_results, bot._last_alert, bot._last_ticks_run) == (results, "danger", 5)
    class Completions:
        def create(self, **kwargs):
            self.kwargs = kwargs
            return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(tool_calls=[], content=""))], usage=None)
    completions = Completions()
    bot.client = SimpleNamespace(chat=SimpleNamespace(completions=completions))
    bot.step(SimpleNamespace(state=lambda: {}))
    observation = json.loads(next(m["content"] for m in completions.kwargs["messages"] if m["role"] == "user"))
    assert observation["last_turn_results"] == results
    assert "nearest_legal_point" in {t["function"]["name"] for t in completions.kwargs["tools"]}
    assert observation["last_turn_alert"] == "danger"


def test_read_results_are_delivered():
    class Game:
        def _call(self, name, **args):
            return [{"x": 3, "y": 4}] if name == "find_sites" else None
        def end_turn(self):
            return {"results": [], "match_over": None}
        def state(self):
            return {}
    env = CrusaderParallelEnv()
    env.agents = ["seat_1"]
    env.games = {"seat_1": Game()}
    env.seats = {"seat_1": 1}
    env.cycles = 0
    _, _, _, _, infos = env.step_orders({"seat_1": [{"name": "find_sites", "arguments": {"building": "woodcutter"}}]})
    assert infos["seat_1"]["read_results"] == [{"name": "find_sites", "result": [{"x": 3, "y": 4}]}]
    assert json.loads(_feedback("{}", infos["seat_1"]))["feedback"]["read_results"]


def test_taskset_reference():
    task = next(iter(CrusaderTaskset(CrusaderTasksetConfig(scenarios=["cpu-rat"])).load()))
    assert task.data.system_prompt.startswith(GAME_REFERENCE)
    assert "Use [] to pass." in task.data.system_prompt
