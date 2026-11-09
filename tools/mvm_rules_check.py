"""Offline tests for the signed-log verification CLI."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile

from mvm_logic import sign_entry
from mvm_verify import verify_file


def main():
    key = b"offline-test-key"
    first = sign_entry(key, {"kind": "start"})
    second = sign_entry(key, {"kind": "slice", "tick": 200}, first["mac"], 1)
    with tempfile.TemporaryDirectory() as temp:
        path = Path(temp) / "match.jsonl"
        path.write_text("\n".join(map(json.dumps, [first, second])) + "\n")
        assert verify_file(path, key)
        env = dict(os.environ, BENCH_LOG_KEY=key.decode())
        cli = [sys.executable, str(Path(__file__).with_name("mvm_verify.py")), str(path)]
        assert subprocess.run(cli, env=env, capture_output=True).returncode == 0
        second["tick"] = 201
        path.write_text("\n".join(map(json.dumps, [first, second])) + "\n")
        assert not verify_file(path, key)
        assert subprocess.run(cli, env=env, capture_output=True).returncode != 0
        path.write_text("")
        assert not verify_file(path, key)
        path.write_text("not json\n")
        assert subprocess.run(cli, env=env, capture_output=True).returncode != 0
    print("MVM-RULES-CHECK PASS")


if __name__ == "__main__":
    main()
