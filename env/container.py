"""Lifecycle of one isolated bridge container."""
import atexit
import hashlib
import hmac
import logging
import os
import secrets
import signal
import socket
import subprocess
import threading
import time
import uuid
from contextlib import contextmanager

from crusader import Game

_active = set()
_previous_handlers = {}
_signal_scopes = 0


def _close_active_containers():
    first_error = None
    for container in list(_active):
        try:
            container.close()
        except OSError as exc:
            if first_error is None:
                first_error = exc
    if first_error is not None:
        raise first_error


def _reap_on_signal(signum, frame):
    previous = _previous_handlers.get(signum, signal.SIG_DFL)
    try:
        _close_active_containers()
    finally:
        # A failed Docker invocation must not swallow the original signal.
        if callable(previous):
            previous(signum, frame)
        elif previous == signal.SIG_DFL:
            signal.signal(signum, signal.SIG_DFL)
            os.kill(os.getpid(), signum)


def _restore_signal_handlers(signals):
    for sig in signals:
        if signal.getsignal(sig) is _reap_on_signal:
            signal.signal(sig, _previous_handlers[sig])
        del _previous_handlers[sig]


def _install_signal_handlers():
    if threading.current_thread() is not threading.main_thread():
        raise RuntimeError("signal handlers require the main thread")
    existing = set(_previous_handlers)
    try:
        for sig in (signal.SIGTERM, signal.SIGINT, signal.SIGHUP):
            if sig not in _previous_handlers:
                _previous_handlers[sig] = signal.getsignal(sig)
                signal.signal(sig, _reap_on_signal)
    except BaseException:
        # Scope entry failed, so its normal exit cleanup will not run.
        _restore_signal_handlers(_previous_handlers.keys() - existing)
        raise


def _register_signals(container):
    _active.add(container)
    if threading.current_thread() is threading.main_thread():
        _install_signal_handlers()


def _unregister_signals(container):
    _active.discard(container)
    if not _active and not _signal_scopes and threading.current_thread() is threading.main_thread():
        _restore_signal_handlers(list(_previous_handlers))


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
    def __init__(self, scenario="pvp-ltn-fast", seed=1, *, url=None, client_factory=None, image=None, log_key=None, vnc=False, vnc_port=None, speed=None):
        self.scenario, self.seed = scenario, seed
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

    def client(self, seat=1):
        return self.client_factory(self.url, self.tokens[seat])

    def start(self):
        if self.url is not None:
            return self
        # A bound exit hook keeps the bridge alive; only Docker startup needs it.
        try:
            atexit.register(self.close)
            command = ["docker", "run", "-d", "--name", self.name, "-p", "127.0.0.1::8000", "-e", f"SCENARIO={self.scenario}", "-e", f"SEED={self.seed}", "-e", f"BENCH_LOG_KEY={self.log_key}"]
            if self.vnc:
                command += ["-e", "VNC=1", "-e", "BENCH_DRAW_EVERY=1", "-p", f"127.0.0.1:{self.vnc_port}:5900"]
            if self.speed is not None:
                command += ["-e", f"BENCH_SPEED={int(self.speed)}"]
            subprocess.run(command + [self.image], check=True, capture_output=True)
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
            self._close_after_failure("startup")
            raise
        return self

    def reset(self, scenario=None, seed=None):
        game = self.client()
        try: return game.reset(scenario=scenario, seed=seed, admin_token=self.reset_token)
        finally: game.close()

    def logs(self, destination):
        if not self.owned: raise RuntimeError("log retrieval requires an owned container")
        subprocess.run(["docker", "cp", f"{self.name}:/var/lib/bench", str(destination)], check=True)

    def close(self):
        atexit.unregister(self.close)
        _unregister_signals(self)
        if self.owned:
            self.owned = False
            self.url = None
            subprocess.run(["docker", "rm", "-f", self.name], check=False, capture_output=True)

    def _close_after_failure(self, phase):
        try:
            self.close()
        except OSError as exc:
            logging.getLogger(__name__).warning("Failed to clean up %s after %s failure: %s", self.name, phase, exc)

    def __enter__(self): return self.start()

    def __exit__(self, exc_type=None, *args):
        if exc_type is not None:
            self._close_after_failure("match")
        else:
            self.close()
