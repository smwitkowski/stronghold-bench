"""Focused safety contracts for the droplet helper."""

import os
from pathlib import Path
import subprocess


SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "on-droplet.sh"


def executable(path, contents):
    path.write_text("#!/bin/sh\n" + contents)
    path.chmod(0o755)


def test_droplet_preserves_remote_results_and_rejects_locked_run(tmp_path):
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    args = tmp_path / "rsync-args"
    marker = tmp_path / "executed"
    executable(bin_dir / "rsync", 'printf "%s\n" "$@" > "$ARGS"\n')
    # Execute the actual remote shell payload with a local lock-file path.
    executable(bin_dir / "ssh", 'shift\ncommand=$(printf "%s" "$1" | sed "s|/var/lock/stronghold-bench.lock|$LOCK|")\nexec sh -c "$command"\n')
    executable(bin_dir / "flock", 'exit 1\n')
    env = os.environ | {"PATH": f"{bin_dir}:{os.environ['PATH']}", "BENCH_HOST": "test-host", "ARGS": str(args), "LOCK": str(tmp_path / "lock")}
    result = subprocess.run(["sh", str(SCRIPT), f"touch {marker}"], env=env, capture_output=True, text=True)
    assert result.returncode != 0
    assert "locked" in result.stderr
    assert not marker.exists()
    options = args.read_text().splitlines()
    for pattern in ("*results*", "runs/", "spend.jsonl", "usage.jsonl"):
        assert ["--exclude", pattern] == options[options.index(pattern) - 1:options.index(pattern) + 1]
    # Protect private saves already on the droplet from --delete when syncing a clean clone.
    assert "--delete" in options and "--filter=P /bridge/saves/*.sav" in options


def test_droplet_requires_host_before_sync(tmp_path):
    env = os.environ.copy()
    env.pop("BENCH_HOST", None)
    result = subprocess.run(["sh", str(SCRIPT), "true"], env=env, capture_output=True, text=True)
    assert result.returncode != 0
    assert "BENCH_HOST" in result.stderr
