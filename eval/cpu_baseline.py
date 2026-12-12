"""Run the fixed RushBot vs Rat SDK baseline on the private Linux game host."""
import json
import logging
import shutil
import signal
import subprocess
import tempfile
import time
from pathlib import Path

from env.container import BridgeContainer
from env.opponents import RushBot

from ._clients import player_clients
from .verify import verify


class MatchDeadline(Exception):
    pass


def _check_removed(name):
    names = subprocess.check_output(['docker', 'ps', '-a', '--format', '{{.Names}}'], text=True)
    if name in names.splitlines():
        raise RuntimeError(f"container not removed: {name}")


def main():
    def expired(*_):
        raise MatchDeadline("900-second wall-clock limit; no game result")

    container = BridgeContainer("cpu-rat", 1)
    bot = RushBot(1)
    start = time.monotonic()
    try:
        with container, player_clients(container, (1,)) as clients:
            game = clients[1]
            previous = signal.signal(signal.SIGALRM, expired)
            try:
                signal.alarm(max(1, 900 - int(time.monotonic() - start)))
                while True:
                    bot.step(game)
                    response = game.end_turn()
                    bot.resolved(response)
                    outcome = response["match_over"]
                    if outcome is not None:
                        break
            finally:
                signal.alarm(0)
                signal.signal(signal.SIGALRM, previous if previous is not None else signal.SIG_DFL)
            with tempfile.TemporaryDirectory() as tmp:
                container.logs(tmp)
                path, = Path(tmp).rglob("episode-*.jsonl")
                audit = verify(path, container.log_key)
                if not audit['valid'] or not audit['slices'] or audit['outcome'] != outcome:
                    raise ValueError(f"SDK/signed log mismatch or invalid log: {audit['errors']}")
                if (audit['start']['scenario_name'], audit['start']['seed']) != ('cpu-rat', 1):
                    raise ValueError("unexpected scenario or seed")
                log = Path('logs') / path.name
                log.parent.mkdir(exist_ok=True)
                shutil.copyfile(path, log)
    except BaseException:
        try:
            _check_removed(container.name)
        except Exception:
            logging.getLogger(__name__).warning("Removal check failed for %s", container.name, exc_info=True)
        raise
    _check_removed(container.name)
    print(json.dumps({
        "outcome": outcome, "slices": bot.turn, "tick": audit['slices'][-1]['tick'],
        "seconds": round(time.monotonic() - start, 1), "log": str(log), "container_removed": True,
    }))
    if outcome.get('winner') not in (1, 2) or outcome.get('error'):
        raise SystemExit("No decisive game result")


if __name__ == '__main__':
    try:
        main()
    except MatchDeadline as exc:
        print(f"TIMEOUT: {exc}")
        raise SystemExit(124)
