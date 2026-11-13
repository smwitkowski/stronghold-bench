"""Shared isolated game-container naming and startup for live MVM tools."""
import os
import subprocess

RESERVED = frozenset({"sc", "rg", "peek8", "g5walls"})


def validate_name(name):
    if not name or name in RESERVED:
        raise ValueError("container name must be nonempty and not reserved")
    return name


def smoke_names(*, fallback_side=False, extra=()):
    side = os.environ.get("BENCH_SIDE")
    other = os.environ.get("CRUSADER_CONTAINER")
    if fallback_side and not side:
        side = (other or "") + "r"
    names = [side, other, *extra]
    for name in names:
        validate_name(name)
    if len(set(names)) != len(names):
        raise ValueError("set distinct isolated BENCH_SIDE and CRUSADER_CONTAINER names")
    return side, other


def start_container(name, args):
    """Start only a new container; never remove an existing container by name."""
    validate_name(name)
    cid = subprocess.run(["docker", "run", "-d", "--name", name, "-p", "127.0.0.1::8000", *args],
                         check=True, capture_output=True, text=True).stdout.strip()
    if not cid:
        raise RuntimeError("docker run returned no container ID")
    return cid
