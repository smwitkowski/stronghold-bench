"""Zero-spend live checks. Run only on a host with the private game image."""
import argparse
import concurrent.futures
import hashlib
import http.client
import json
import tempfile
import time
from contextlib import closing, contextmanager
from pathlib import Path

from crusader import CrusaderError, Game

from env.container import BridgeContainer
from env.opponents import NopBot, RushBot

from ._clients import close_clients
from .replay import replay_verified
from .verify import read_log, verify


def _logs(container, directory):
    container.logs(directory)
    paths = list(Path(directory).rglob("episode-*.jsonl"))
    assert paths, "no canonical episode logs"
    return [read_log(path) for path in paths]


@contextmanager
def _player_games(container, players):
    games = {}
    try:
        for player in players:
            games[player] = container.client(player)
        yield games
    finally:
        close_clients(games.values())


def _run_match(container, bots, slices=3):
    with _player_games(container, bots) as games:
        for _ in range(slices):
            for p, bot in bots.items():
                bot.step(games[p])
            with concurrent.futures.ThreadPoolExecutor(max_workers=len(games)) as pool:
                futures = {p: pool.submit(game.end_turn) for p, game in games.items()}
                results = {p: future.result() for p, future in futures.items()}
            for p, bot in bots.items():
                bot.resolved(results[p])
            if any(result.get("match_over") for result in results.values()):
                break


def cpu():
    with BridgeContainer("cpu-rat", 1) as container:
        _run_match(container, {1: RushBot(1)})
        with tempfile.TemporaryDirectory() as directory:
            logs = _logs(container, directory)
            assert all(verify(log, container.log_key)["valid"] for log in logs)
            assert any(verify(log, container.log_key)["slices"] for log in logs)
    print("LIVE-CPU PASS")


def trade():
    with BridgeContainer("cpu-rat", 1) as container, closing(container.client(1)) as game:
        for building in ("granary", "market"):
            if not any(b["type"] == building for b in game.state()["buildings"]):
                site = game.find_sites(building, limit=1)[0]
                game.build(building, site["x"], site["y"])
                game.end_turn()
        for qty, lots in ((20, 4), (-5, 1)):
            game.trade("apples", qty)
            settled, = game.end_turn(max_ticks=10)["results"]
            assert settled["ok"] and settled["result"]["completed"] == lots
            if qty < 0:
                assert settled["result"]["sold_qty"] == -qty
        assert game.end_turn()["ticks_run"] > 0
        with tempfile.TemporaryDirectory() as directory:
            log, = _logs(container, directory)
            assert verify(log, container.log_key)["valid"]
            trades = [e for e in log if e["kind"] == "command" and e["cmd"] == "trade"]
            assert [(e["ok"], e["completed"], e["lots"]) for e in trades] == [(True, 4, 4), (True, 1, 1)]
    print("LIVE-TRADE PASS")


def pvp_replay():
    with BridgeContainer("pvp-ltn-fast", 1) as original:
        _run_match(original, {1: RushBot(1), 2: NopBot(2)})
        with tempfile.TemporaryDirectory() as directory:
            logs = _logs(original, directory)
            assert len(logs) == 1 and verify(logs[0], original.log_key)["valid"]
            for _ in range(2):
                assert replay_verified(logs[0], original.log_key) == "REPLAY-SAME"
    print("REPLAY-SAME 2/2")
    print("LIVE-PVP PASS")


def _snapshot(container):
    with _player_games(container, (1, 2)) as games:
        states = [game.state() for game in games.values()]
        assert all(state["tick"] == 0 for state in states)
        return hashlib.sha256(json.dumps(states, sort_keys=True).encode()).hexdigest()


def reset():
    with BridgeContainer("pvp-ltn-fast", 1) as container:
        import subprocess
        def container_id():
            return subprocess.run(["docker", "inspect", "--format", "{{.Id}}", container.name],
                                  check=True, capture_output=True, text=True).stdout.strip()
        identity = container_id()
        before = _snapshot(container)
        _run_match(container, {1: NopBot(1), 2: NopBot(2)})
        start = time.monotonic()
        container.reset(scenario="pvp-ltn-fast", seed=1)
        assert time.monotonic() - start < 20
        assert container.owned and container_id() == identity
        assert _snapshot(container) == before
    print("LIVE-RESET PASS")


def negative():
    with BridgeContainer("cpu-rat", 1) as container:
        bad = Game.connect(container.url, "invalid")
        clients = [bad]
        try:
            game = container.client(1)
            clients.append(game)
            for call, status in ((bad.state, 401), (lambda: game._call("build", building="invalid"), 400),
                                 (lambda: game.reset(admin_token="invalid"), 401)):
                try: call()
                except CrusaderError as exc: assert exc.status == status
                else: raise AssertionError(f"expected HTTP {status}")
            parsed = game._parsed
            conn = http.client.HTTPConnection(parsed.hostname, parsed.port)
            try:
                conn.request("POST", "/api/state", b"{", {"Authorization": "Bearer " + container.tokens[1]})
                with conn.getresponse() as response:
                    body = json.loads(response.read())
                    assert response.status == 400 and body.get("stage") == "parse"
            finally: conn.close()
            assert isinstance(game.state(), dict)
        finally:
            close_clients(reversed(clients))
    print("LIVE-NEGATIVE PASS")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--mode", choices=("cpu", "trade", "pvp-replay", "reset", "env", "negative", "all"), required=True)
    mode = parser.parse_args().mode
    modes = {"cpu": cpu, "trade": trade, "pvp-replay": pvp_replay, "reset": reset, "negative": negative, "env": env}
    for name in modes if mode == "all" else [mode]: modes[name]()


def env():
    import asyncio
    import subprocess
    from env.parallel_env import CrusaderParallelEnv
    from env.verifiers_env import run_local_rollout

    def running():
        result = subprocess.run(["docker", "ps", "-aq", "--filter", "name=crusader-"],
                                check=True, capture_output=True, text=True)
        return set(result.stdout.splitlines())

    baseline = running()
    with tempfile.TemporaryDirectory() as directory:
        captured = []
        class AuditedContainer(BridgeContainer):
            def close(self):
                if self.owned:
                    target = Path(directory) / str(len(captured))
                    target.mkdir()
                    try:
                        logs = _logs(self, target)
                        assert all(verify(log, self.log_key)["valid"] for log in logs)
                        assert any(verify(log, self.log_key)["slices"] for log in logs)
                        captured.append(True)
                    finally:
                        super().close()
                else:
                    super().close()
        parallel = CrusaderParallelEnv(scenarios=["cpu-rat"], container_factory=AuditedContainer, max_cycles=3)
        try:
            observations, _ = parallel.reset(seed=1)
            for _ in range(3):
                observations, rewards, terms, truncs, infos = parallel.step({a: 0 for a in parallel.agents})
                assert all(isinstance(value, (int, float)) for value in rewards.values())
                if not parallel.agents: break
        finally:
            parallel.close()
        def backend(task, opponent):
            return CrusaderParallelEnv(scenarios=[task.data.scenario], container_factory=AuditedContainer, max_cycles=3)
        trace = asyncio.run(run_local_rollout(scenario="cpu-rat", seed=1, max_slices=3, backend_factory=backend))
        assert "game_reward" in trace.rewards and "shaped_reward" in trace.rewards
        assert len(captured) == 2
    assert running() == baseline, "crusader containers leaked or pre-existing containers changed"
    print("LIVE-ENV PASS")


if __name__ == "__main__":
    main()
