import asyncio
import json

import pytest

from env.verifiers_env import CrusaderTaskset, CrusaderTasksetConfig
from rl.rollout import OpenAIPolicy, rollout, run_batch


class Backend:
    def __init__(self):
        self.agents = ["seat_1"]
        self.closed = False
        self.orders = []
    def reset(self, seed):
        return {"seat_1": {"seed": seed}}, {"seat_1": {}}
    def step_orders(self, orders):
        self.orders.append(orders)
        return ({"seat_1": {}}, {"seat_1": 1.25}, {"seat_1": True},
                {"seat_1": False}, {"seat_1": {"shaped_reward": .25, "outcome": "win"}})
    def close(self):
        self.closed = True


def test_offline_client_batch_and_trajectory():
    backends = []
    tasks = []
    seen = []
    completion = '[{"cmd":"set_tax","args":{"level":1}}]'

    def backend_factory(task, opponent):
        tasks.append(task)
        backend = Backend()
        backends.append(backend)
        return backend
    def policy_factory(**kwargs):
        async def policy(messages):
            seen.append(messages)
            return completion
        return policy
    def transport(url, request):
        assert url == "http://fake/rollout"
        return asyncio.run(run_batch(request, policy_factory=policy_factory, backend_factory=backend_factory))

    result = rollout("http://fake", {"seeds": [3, 4], "policy": {}}, transport=transport)
    assert [episode["seed"] for episode in result["episodes"]] == [3, 4]
    taskset = CrusaderTaskset(CrusaderTasksetConfig(scenarios=["cpu-rat"]))
    prompt = next(taskset.load()).data.system_prompt
    for episode, task, messages, backend in zip(result["episodes"], tasks, seen, backends, strict=True):
        assert (episode["scenario"], task.data.scenario) == ("cpu-rat", "cpu-rat")
        assert episode["seed"] == task.data.seed
        assert task.data.system_prompt == prompt
        assert messages[0] == {"role": "system", "content": prompt}
        assert messages[1]["role"] == "user"
        assert json.loads(messages[1]["content"])["observation"] == {"seed": episode["seed"]}
        assert episode["turns"] == [{"messages": messages, "completion": completion}]
        assert episode["rewards"] == {"game_reward": 1.0, "shaped_reward": .25}
        assert episode["metadata"] == {"game_info": {"shaped_reward": .25, "outcome": "win"}}
        assert backend.closed and backend.orders == [{"seat_1": json.loads(completion)}]


@pytest.mark.parametrize("failure", ["reset", "policy", "step"])
def test_batch_closes_failed_episode_and_stops_before_next_seed(failure):
    events = []
    error = RuntimeError(failure)

    def record(seed, stage):
        events.append((seed, stage))
        if seed == 4 and stage == failure:
            raise error

    class TrackedBackend(Backend):
        def __init__(self, task, opponent):
            super().__init__()
            self.seed = task.data.seed
            record(self.seed, "open")

        def reset(self, seed):
            record(seed, "reset")
            return super().reset(seed)

        def step_orders(self, orders):
            record(self.seed, "step")
            return super().step_orders(orders)

        def close(self):
            super().close()
            record(self.seed, "close")

    async def policy(messages):
        record(json.loads(messages[1]["content"])["observation"]["seed"], "policy")
        return "[]"

    request = {"seeds": [3, 4, 5], "policy": {}}
    with pytest.raises(RuntimeError) as caught:
        asyncio.run(run_batch(request, policy_factory=lambda: policy, backend_factory=TrackedBackend))

    assert caught.value is error
    stages = ["open", "reset", "policy", "step", "close"]
    assert events == (
        [(3, stage) for stage in stages]
        + [(4, stage) for stage in stages[: stages.index(failure) + 1]]
        + [(4, "close")]
    )


def test_cancelling_batch_during_policy_closes_backend_without_submitting_orders():
    backend = Backend()
    started = []

    def backend_factory(task, opponent):
        started.append(task.data.seed)
        return backend

    async def cancel_during_turn():
        waiting = asyncio.Event()

        async def policy(messages):
            waiting.set()
            await asyncio.Future()

        request = {"seeds": [3, 4], "policy": {}}
        batch = asyncio.create_task(run_batch(request, policy_factory=lambda: policy, backend_factory=backend_factory))
        await asyncio.wait_for(waiting.wait(), timeout=5)
        batch.cancel()
        with pytest.raises(asyncio.CancelledError):
            await batch
        assert backend.closed
        assert not backend.orders
        assert started == [3]

    asyncio.run(cancel_during_turn())


def test_openai_policy_offline():
    requests = []
    def transport(payload):
        requests.append(payload)
        return {"choices": [{"message": {"content": "[]"}}]}
    policy = OpenAIPolicy("https://example.invalid/v1", "model", transport=transport)
    assert asyncio.run(policy([{"role": "user", "content": "go"}])) == "[]"
    assert requests[0]["stream"] is False
    assert requests[0]["model"] == "model"


def test_http_handler_without_socket(monkeypatch):
    import io

    import rl.rollout as module

    captured = {}
    class FakeServer:
        def __init__(self, address, handler):
            captured["handler"] = handler
    monkeypatch.setattr(module, "ThreadingHTTPServer", FakeServer)
    async def runner(payload):
        return {"episodes": [{"seed": payload["seeds"][0]}]}
    module.create_server(runner=runner)
    handler = captured["handler"].__new__(captured["handler"])
    body = json.dumps({"seeds": [7]}).encode()
    handler.path = "/rollout"
    handler.headers = {"Content-Length": str(len(body))}
    handler.rfile = io.BytesIO(body)
    handler.wfile = io.BytesIO()
    handler.send_response = lambda status: captured.update(status=status)
    handler.send_header = lambda key, value: None
    handler.end_headers = lambda: None
    handler.do_POST()
    assert captured["status"] == 200
    assert json.loads(handler.wfile.getvalue()) == {"episodes": [{"seed": 7}]}

