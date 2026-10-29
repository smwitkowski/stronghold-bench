"""Collect hook: tell the bridge the agent is done, so it plays out the budget and signs the end entry.
Run inside the game container: python3 /opt/bench/bridge/finish.py"""
import hashlib
import hmac
import os
import urllib.request
from pathlib import Path

key = (os.environ.get("BENCH_LOG_KEY") or (Path(__file__).parent / "log.key").read_text().strip()).encode()
req = urllib.request.Request("http://127.0.0.1:8000/finish", method="POST",
                             headers={"x-bench-finish": hmac.new(key, b"finish", hashlib.sha256).hexdigest()})
print(urllib.request.urlopen(req, timeout=1800).read().decode())
