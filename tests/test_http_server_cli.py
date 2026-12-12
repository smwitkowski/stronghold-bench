import http.server
import runpy
import subprocess
import sys
from pathlib import Path
from unittest.mock import Mock

import pytest


@pytest.mark.parametrize("script", ["eval/codex_relay.py", "rl/rollout.py"])
def test_server_cli_closes_listener_on_interrupt(script, monkeypatch, tmp_path):
    monkeypatch.setattr(sys, "argv", [script])
    if script == "eval/codex_relay.py":
        monkeypatch.setenv("HOME", str(tmp_path))
        monkeypatch.setenv("CODEX_RELAY_TOKEN", "offline")
        monkeypatch.setattr(subprocess, "run", Mock(side_effect=FileNotFoundError))

    # Retain the server so garbage collection cannot mask a missing close.
    with http.server.ThreadingHTTPServer(("127.0.0.1", 0), http.server.BaseHTTPRequestHandler) as server:
        monkeypatch.setattr(http.server, "ThreadingHTTPServer", Mock(return_value=server))
        monkeypatch.setattr(server, "serve_forever", Mock(side_effect=KeyboardInterrupt))
        with pytest.raises(KeyboardInterrupt):
            runpy.run_path(str(Path(__file__).resolve().parents[1] / script), run_name="__main__")
        assert server.fileno() == -1
