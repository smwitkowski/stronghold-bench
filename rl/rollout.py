"""Offline-testable single-agent rollouts and a small JSON-over-HTTP transport.

Run the server: PYTHONPATH=.:bridge:sdk python -m rl.rollout.
The server has no authentication; bind it only to a trusted interface and use a
secure tunnel when accessing it remotely. It may contact the supplied policy URL.
"""
from __future__ import annotations

import asyncio
import json
from contextlib import asynccontextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from types import SimpleNamespace
from urllib.request import Request, urlopen

from bridge.commands import GAME_REFERENCE
from env.verifiers_env import CrusaderSingleEnv, CrusaderSingleEnvConfig, CrusaderTask, CrusaderTaskData


def post_json(url, data):
    request = Request(url, data=json.dumps(data).encode(), headers={"Content-Type": "application/json"}, method="POST")
    with urlopen(request, timeout=300) as response:
        return json.load(response)


class OpenAIPolicy:
    def __init__(self, base_url, model, *, api_key=None, transport=None):
        self.url = base_url.rstrip("/") + "/chat/completions"
        self.model = model
        self.api_key = api_key
        self.transport = transport or self._send

    def _send(self, payload):
        headers = {"Content-Type": "application/json"}
        if self.api_key:
            headers["Authorization"] = "Bearer " + self.api_key
        request = Request(self.url, data=json.dumps(payload).encode(), headers=headers, method="POST")
        with urlopen(request, timeout=300) as response:
            return json.load(response)

    async def __call__(self, messages):
        result = await asyncio.to_thread(self.transport, {"model": self.model, "messages": messages, "max_tokens": 1024, "stream": False})
        return result["choices"][0]["message"]["content"]


async def run_rollout(scenario="cpu-rat", seed=0, max_slices=100, shaping=False, *, policy, backend_factory=None):
    """Run one CPU episode. policy(messages) is an async callable returning text."""
    system = GAME_REFERENCE + '\n\nPlay Stronghold. Reply with JSON orders: [{"cmd": "set_tax", "args": {"level": 1}}]. Use [] to pass.'
    turns = []

    class Trace:
        def __init__(self):
            self.rewards = {}
            self.info = {}
        def record_reward(self, name, value, weight=1.0):
            self.rewards[name] = value

    class Interaction:
        def __init__(self):
            self.trace = Trace()
        async def turn(self, message):
            messages = [{"role": "system", "content": system}, {"role": "user", "content": message}]
            completion = await policy(messages)
            turns.append({"messages": messages, "completion": completion})
            return SimpleNamespace(terminated=False, last_reply=completion, messages=[])

    class Agent:
        @asynccontextmanager
        async def interaction(self, task):
            self.current = Interaction()
            yield self.current

    config = CrusaderSingleEnvConfig(taskset={"scenarios": [scenario]}, max_slices=max_slices, shaping=shaping)
    env = CrusaderSingleEnv(config)
    if backend_factory is not None:
        env.backend_factory = backend_factory
    task = CrusaderTask(CrusaderTaskData(scenario=scenario, seed=seed, system_prompt=system))
    agent = Agent()
    await env.run(task, SimpleNamespace(player=agent))
    return {"scenario": scenario, "seed": seed, "turns": turns,
            "rewards": agent.current.trace.rewards, "metadata": agent.current.trace.info}


async def run_batch(request, *, policy_factory=OpenAIPolicy, backend_factory=None):
    """Run each requested seed sequentially and return JSON-compatible episodes."""
    policy = policy_factory(**request["policy"])
    episodes = []
    for seed in request["seeds"]:
        episodes.append(await run_rollout(request.get("scenario", "cpu-rat"), seed,
            request.get("max_slices", 100), request.get("shaping", False),
            policy=policy, backend_factory=backend_factory))
    return {"episodes": episodes}


def create_server(address=("127.0.0.1", 8001), *, runner=run_batch):
    """Create an unstarted HTTP server; runner is an async batch callable."""
    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            if self.path != "/rollout":
                self.send_error(404)
                return
            try:
                length = int(self.headers["Content-Length"])
                if not 0 < length <= 1_000_000:
                    raise ValueError("invalid request size")
                payload = json.loads(self.rfile.read(length))
                result = asyncio.run(runner(payload))
                body = json.dumps(result).encode()
                status = 200
            except (ValueError, KeyError, TypeError) as exc:
                body = json.dumps({"error": str(exc)}).encode()
                status = 400
            except Exception:
                body = b'{"error": "rollout failed"}'
                status = 500
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
    return ThreadingHTTPServer(address, Handler)


def rollout(base_url, request, *, transport=post_json):
    """Submit a batch to a rollout server; transport(url, payload) can be faked."""
    return transport(base_url.rstrip("/") + "/rollout", request)


if __name__ == "__main__":
    create_server().serve_forever()
