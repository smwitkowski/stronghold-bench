"""Lifecycle of one isolated bridge container."""
import atexit
from contextlib import contextmanager, suppress
import hashlib
import hmac
import os
import secrets
import signal
import threading
import socket
import subprocess
import time
import uuid
from crusader import Game

from bridge.referee import ADMISSION_ENV, FLUSH_ORDER_ENV
from bridge.replay_capture import CAPTURE_ENV

SCENARIO_MOUNT = "/opt/bench/skills-scenarios"
_active = set()
_previous_handlers = {}
_signal_scopes = 0


def _reap_on_signal(signum, frame):
    previous = _previous_handlers.get(signum, signal.SIG_DFL)
    for container in list(_active):
        # A failed removal must leave the other cleanups and signal chain intact.
        with suppress(Exception):
            container.close()
    if callable(previous):
        previous(signum, frame)
    elif previous == signal.SIG_DFL:
        signal.signal(signum, signal.SIG_DFL)
        os.kill(os.getpid(), signum)


def _install_signal_handlers():
    if threading.current_thread() is not threading.main_thread():
        raise RuntimeError("signal handlers require the main thread")
    for sig in (signal.SIGTERM, signal.SIGINT, signal.SIGHUP):
        if sig not in _previous_handlers:
            _previous_handlers[sig] = signal.getsignal(sig)
            signal.signal(sig, _reap_on_signal)


def _register_signals(container):
    _active.add(container)
    if threading.current_thread() is threading.main_thread():
        _install_signal_handlers()


def _unregister_signals(container):
    _active.discard(container)
    if not _active and not _signal_scopes and threading.current_thread() is threading.main_thread():
        for sig, previous in list(_previous_handlers.items()):
            if signal.getsignal(sig) is _reap_on_signal:
                signal.signal(sig, previous)
            del _previous_handlers[sig]


@contextmanager
def container_signal_scope():
    """Install reaping handlers on the main thread around worker-owned containers."""
    global _signal_scopes
    _install_signal_handlers()
    _signal_scopes += 1
    try:
        yield
    finally:
        _signal_scopes -= 1
        _unregister_signals(None)


class BridgeContainer:
    def __init__(self, scenario="pvp-ltn-fast", seed=1, *, url=None, client_factory=None, image=None, log_key=None, vnc=False, vnc_port=None, speed=None, flush_order=None, admission=None, scenario_dir=None):
        self.scenario, self.seed = scenario, seed
        # A host directory of scenario files mounted read-only as the bridge's SCENARIO_DIR (eval.skills challenge
        # scenarios); None keeps the image's own bridge/scenarios.
        self.scenario_dir = scenario_dir
        self.flush_order = flush_order  # None: the bridge's default rule (bridge.referee.FLUSH_ORDER)
        self.admission = admission  # None: the bridge's default rule (bridge.referee.ADMISSION)
        self.vnc, self.vnc_port, self.speed = vnc, vnc_port, speed
        if vnc and vnc_port is None:
            with socket.socket() as sock:
                sock.bind(("127.0.0.1", 0))
                self.vnc_port = sock.getsockname()[1]
        self.url = url if url is not None else ("http://mock" if client_factory is not None else None)
        self.client_factory = client_factory or Game.connect
        self.image = image or os.getenv("BENCH_IMAGE", "crusader-base:rl-v2")
        self.log_key = log_key or os.getenv("BENCH_LOG_KEY") or secrets.token_hex(32)
        self.name = "crusader-" + uuid.uuid4().hex[:8]
        self.owned = False
        self.tokens = {p: hmac.new(self.log_key.encode(), f"mvm-player-{p}".encode(), hashlib.sha256).hexdigest() for p in (1, 2)}
        self.reset_token = hmac.new(self.log_key.encode(), b"reset", hashlib.sha256).hexdigest()
        atexit.register(self.close)

    def client(self, seat=1):
        return self.client_factory(self.url, self.tokens[seat])

    def start(self):
        atexit.unregister(self.close)
        atexit.register(self.close)
        if self.url is not None:
            return self
        try:
            command = ["docker", "run", "-d", "--name", self.name, "-p", "127.0.0.1::8000", "-e", f"SCENARIO={self.scenario}", "-e", f"SEED={self.seed}", "-e", "BENCH_LOG_KEY"]
            if self.vnc:
                command += ["-e", "VNC=1", "-e", "BENCH_DRAW_EVERY=1", "-p", f"127.0.0.1:{self.vnc_port}:5900"]
            if self.speed is not None:
                command += ["-e", f"BENCH_SPEED={int(self.speed)}"]
            if self.scenario_dir is not None:
                command += ["-v", f"{os.path.abspath(self.scenario_dir)}:{SCENARIO_MOUNT}:ro", "-e", f"SCENARIO_DIR={SCENARIO_MOUNT}"]
            if self.flush_order is not None:
                command += ["-e", f"{FLUSH_ORDER_ENV}={self.flush_order}"]
            if self.admission is not None:
                command += ["-e", f"{ADMISSION_ENV}={self.admission}"]
            if CAPTURE_ENV in os.environ:  # the referee reads the replay-capture opt-out inside the container
                command += ["-e", f"{CAPTURE_ENV}={os.environ[CAPTURE_ENV]}"]
            # The key reaches docker through its environment (`-e NAME` copies the value), never its arguments, so a
            # failed launch's CalledProcessError, which prints the command, cannot leak it.
            subprocess.run(command + [self.image], check=True, capture_output=True,
                           env={**os.environ, "BENCH_LOG_KEY": self.log_key})
            self.owned = True
            _register_signals(self)
            result = subprocess.run(["docker", "port", self.name, "8000/tcp"], check=True, capture_output=True, text=True)
            port = int(result.stdout.strip().splitlines()[0].rsplit(":", 1)[1])
            self.url = f"http://127.0.0.1:{port}"
            deadline = time.monotonic() + 120
            while True:
                game = self.client()
                try:
                    game.health(); break
                except Exception:
                    if time.monotonic() >= deadline: raise
                    time.sleep(.25)
                finally:
                    game.close()
        except BaseException:
            self.close(); raise
        return self

    def reset(self, scenario=None, seed=None):
        game = self.client()
        try: return game.reset(scenario=scenario, seed=seed, admin_token=self.reset_token)
        finally: game.close()

    def logs(self, destination):
        if not self.owned: raise RuntimeError("log retrieval requires an owned container")
        subprocess.run(["docker", "cp", f"{self.name}:/var/lib/bench", str(destination)], check=True)

    def replays(self, destination, timeout=None):
        """Copy the unsigned replay captures, kept apart from the canonical logs (bridge REPLAY_DIR), within timeout s."""
        if not self.owned: raise RuntimeError("replay retrieval requires an owned container")
        subprocess.run(["docker", "cp", f"{self.name}:/var/lib/bench-replay", str(destination)], check=True, capture_output=True,
                       timeout=timeout)

    def close(self):
        atexit.unregister(self.close)
        _unregister_signals(self)
        if self.owned:
            self.owned = False
            subprocess.run(["docker", "rm", "-f", self.name], check=False, capture_output=True)
            self.url = None

    def __enter__(self): return self.start()
    def __exit__(self, *args): self.close()
