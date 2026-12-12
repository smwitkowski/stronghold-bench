import asyncio
import json
from contextlib import ExitStack
from http.client import HTTPConnection, parse_headers
from io import BytesIO
from threading import Barrier, Thread
from unittest.mock import AsyncMock, Mock

import pytest

from env.verifiers_env import CrusaderTaskset, CrusaderTasksetConfig
from rl.rollout import OpenAIPolicy, create_server, rollout, run_batch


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


@pytest.mark.parametrize("stop", ["terminated", "truncated", "slice_limit"])
def test_multi_turn_batch_preserves_feedback_and_reward_breakdown(monkeypatch, stop):
    first_info = {"shaped_reward": 0.25, "read_results": [{"name": "state", "result": {"gold": 100}}]}
    # Only the outer slice limit leaves the backend mid-episode with residual shaping.
    final_delta = -0.125 if stop == "slice_limit" else -0.25
    final_info = {"shaped_reward": final_delta, "read_results": []}
    game_reward = 1.0 if stop == "terminated" else 0.0

    class TwoTurnBackend(Backend):
        def step_orders(self, orders):
            self.orders.append(orders)
            if len(self.orders) == 1:
                return ({"seat_1": {"tick": 1}}, {"seat_1": 0.25}, {"seat_1": False},
                        {"seat_1": False}, {"seat_1": first_info})
            return ({"seat_1": {}}, {"seat_1": game_reward + final_delta},
                    {"seat_1": stop == "terminated"}, {"seat_1": stop == "truncated"},
                    {"seat_1": final_info})

    backend = TwoTurnBackend()
    factory = Mock(return_value=backend)
    monkeypatch.setattr("env.parallel_env.CrusaderParallelEnv", factory)
    limit = 2 if stop == "slice_limit" else 5
    request = {"seeds": [7], "policy": {}, "max_slices": limit, "shaping": True}
    read = {"cmd": "state", "args": {}}
    adjust = {"cmd": "set_tax", "args": {"level": 1}}
    replies = [json.dumps([read]), json.dumps({"orders": [adjust]})]
    policy = AsyncMock(side_effect=replies)

    result = asyncio.run(run_batch(request, policy_factory=lambda: policy))

    factory.assert_called_once_with(scenarios=["cpu-rat"], shaping=True, max_cycles=limit)
    assert backend.closed and backend.orders == [{"seat_1": [read]}, {"seat_1": [adjust]}]
    episode, = result["episodes"]
    assert [turn["completion"] for turn in episode["turns"]] == replies
    assert [turn["messages"] for turn in episode["turns"]] == [call.args[0] for call in policy.await_args_list]
    first, second = [json.loads(turn["messages"][1]["content"]) for turn in episode["turns"]]
    assert first["observation"] == {"seed": 7} and first["feedback"] == {}
    assert second["observation"] == {"tick": 1} and second["feedback"] == first_info
    assert episode["metadata"] == {"game_info": final_info}
    assert episode["rewards"] == {"game_reward": game_reward, "shaped_reward": 0.25 + final_delta}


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


def _assert_json_post(opener, url, payload, authorization=None):
    opener.assert_called_once()
    request, = opener.call_args.args
    assert opener.call_args.kwargs["timeout"] == 300
    assert request.full_url == url
    assert request.get_method() == "POST"
    assert request.get_header("Content-type") == "application/json"
    assert request.get_header("Authorization") == authorization
    assert json.loads(request.data) == payload
    assert opener.return_value.closed


def test_default_rollout_client_posts_batch_and_decodes_episodes(monkeypatch):
    opener = Mock(return_value=BytesIO(b'{"episodes":[{"seed":7}]}'))
    monkeypatch.setattr("rl.rollout.urlopen", opener)
    batch = {"seeds": [7], "policy": {"base_url": "https://model.invalid/v1", "model": "demo"}}

    assert rollout("https://worker.invalid/jobs/", batch) == {"episodes": [{"seed": 7}]}
    _assert_json_post(opener, "https://worker.invalid/jobs/rollout", batch)


@pytest.mark.parametrize("api_key, authorization", [(None, None), ("dummy", "Bearer dummy")])
def test_default_policy_posts_chat_with_optional_authorization(monkeypatch, api_key, authorization):
    opener = Mock(return_value=BytesIO(b'{"choices":[{"message":{"content":"[]"}}]}'))
    monkeypatch.setattr("rl.rollout.urlopen", opener)
    policy = OpenAIPolicy("https://model.invalid/v1/", "demo", api_key=api_key)
    messages = [{"role": "user", "content": "café"}]

    assert asyncio.run(policy(messages)) == "[]"
    _assert_json_post(opener, "https://model.invalid/v1/chat/completions", {
        "model": "demo", "messages": messages, "max_tokens": 1024, "stream": False,
    }, authorization)


@pytest.mark.parametrize("client", ["rollout", "policy"])
def test_default_client_closes_truncated_json_response(monkeypatch, client):
    response = BytesIO(b'{"partial":')
    monkeypatch.setattr("rl.rollout.urlopen", Mock(return_value=response))

    with pytest.raises(json.JSONDecodeError):
        if client == "rollout":
            rollout("https://worker.invalid", {"seeds": []})
        else:
            policy = OpenAIPolicy("https://model.invalid/v1", "demo")
            asyncio.run(policy([]))
    assert response.closed


@pytest.mark.parametrize("client", ["rollout", "policy"])
@pytest.mark.parametrize("failure", [TimeoutError, json.JSONDecodeError, None])
def test_default_client_response_close_error(monkeypatch, client, failure):
    close_error = OSError("response close failed")

    class Response(BytesIO):
        def close(self):
            super().close()
            raise close_error

    response = Response(b'{' if failure is json.JSONDecodeError else b'{}')
    if failure is TimeoutError:
        monkeypatch.setattr(response, "read", Mock(side_effect=TimeoutError("response read timed out")))
    opener = Mock(return_value=response)
    monkeypatch.setattr("rl.rollout.urlopen", opener)

    with pytest.raises(failure or OSError) as exc:
        if client == "rollout":
            rollout("https://worker.invalid", {"seeds": []})
        else:
            policy = OpenAIPolicy("https://model.invalid/v1", "demo")
            asyncio.run(policy([]))
    assert response.closed
    opener.assert_called_once()
    if failure is TimeoutError:
        # asyncio can reconstruct TimeoutError at the worker thread boundary.
        assert str(exc.value) == "response read timed out"
    elif failure is json.JSONDecodeError:
        assert exc.value.__cause__ is close_error
    else:
        assert exc.value is close_error


def _post(monkeypatch, runner, body, *, path="/rollout", length=None):
    """Exercise the real HTTP parser and response writer without binding a port."""
    import rl.rollout as module

    monkeypatch.setattr(module, "ThreadingHTTPServer", lambda address, handler: handler)
    handler = module.create_server(runner=runner)
    if length is None:
        length = len(body)
    request = f"POST {path} HTTP/1.0\r\nContent-Length: {length}\r\n\r\n".encode()
    connection = Mock()
    connection.makefile.return_value = BytesIO(request + body)
    response = BytesIO()
    connection.sendall.side_effect = response.write
    handler(connection, ("127.0.0.1", 1), None)

    response.seek(0)
    status = int(response.readline().split()[1])
    headers = parse_headers(response)
    data = response.read()
    assert int(headers["Content-Length"]) == len(data)
    if status == 404:
        return status, None  # Standard library HTML error page.
    assert headers["Content-Type"] == "application/json"
    return status, json.loads(data)


@pytest.mark.parametrize("fail_second", [False, True])
def test_concurrent_http_rollouts_isolate_policies_and_backends(fail_second):
    # Neither request can finish until both reach their own policy call.
    both_ready = Barrier(2, timeout=5)
    backends = {31: Backend(), 42: Backend()}
    orders = {level: [{"cmd": "set_tax", "args": {"level": level}}] for level in (1, 2)}

    def policy_factory(level):
        async def policy(messages):
            both_ready.wait()
            if fail_second and level == 2:
                raise RuntimeError("private policy detail")
            return json.dumps(orders[level])
        return policy

    async def runner(request):
        return await run_batch(request, policy_factory=policy_factory,
                               backend_factory=lambda task, opponent: backends[task.data.seed])

    with create_server(("127.0.0.1", 0), runner=runner) as server, ExitStack() as stack:
        thread = Thread(target=server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True)
        thread.start()
        stack.callback(thread.join)
        stack.callback(server.shutdown)
        clients = {}
        for level, seed in enumerate(backends, start=1):
            client = HTTPConnection("127.0.0.1", server.server_port, timeout=10)
            stack.callback(client.close)
            body = json.dumps({"seeds": [seed], "policy": {"level": level}})
            client.request("POST", "/rollout", body, {"Content-Type": "application/json"})
            clients[seed] = client

        for level, (seed, client) in enumerate(clients.items(), start=1):
            with client.getresponse() as response:
                data = json.load(response)
                assert backends[seed].closed
                if fail_second and level == 2:
                    assert response.status == 500 and data == {"error": "rollout failed"}
                    assert not backends[seed].orders
                    continue
                assert response.status == 200
                episode, = data["episodes"]
                turn, = episode["turns"]
                assert episode["seed"] == seed
                assert json.loads(turn["messages"][1]["content"])["observation"] == {"seed": seed}
                assert json.loads(turn["completion"]) == orders[level]
                assert backends[seed].orders == [{"seat_1": orders[level]}]


def test_http_handler_accepts_limit_and_reads_only_declared_bytes(monkeypatch):
    result = {"episodes": [{"seed": 7}]}
    runner = AsyncMock(return_value=result)
    body = b'{"seeds":[7]}'.ljust(1_000_000)
    assert _post(monkeypatch, runner, body + b"extra", length=len(body)) == (200, result)
    runner.assert_awaited_once_with({"seeds": [7]})


@pytest.mark.parametrize("length", [0, -1, 1_000_001])
def test_http_handler_rejects_invalid_sizes_before_dispatch(monkeypatch, length):
    runner = AsyncMock()
    assert _post(monkeypatch, runner, b"{}", length=length) == (400, {"error": "invalid request size"})
    runner.assert_not_called()


def test_http_handler_rejects_invalid_json_before_dispatch(monkeypatch):
    runner = AsyncMock()
    status, result = _post(monkeypatch, runner, b"{")
    assert status == 400
    assert result["error"]
    runner.assert_not_called()


def test_http_handler_rejects_unknown_route_before_dispatch(monkeypatch):
    runner = AsyncMock()
    assert _post(monkeypatch, runner, b"{}", path="/other") == (404, None)
    runner.assert_not_called()


@pytest.mark.parametrize(("failure", "status", "error"), [
    (ValueError("invalid scenario"), 400, "invalid scenario"),
    (RuntimeError("internal backend detail"), 500, "rollout failed"),
])
def test_http_handler_only_reports_runner_validation_details(monkeypatch, failure, status, error):
    runner = AsyncMock(side_effect=failure)
    assert _post(monkeypatch, runner, b"{}") == (status, {"error": error})
    runner.assert_awaited_once_with({})
