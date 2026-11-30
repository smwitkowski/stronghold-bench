"""Strict replay of the referee's signed input stream."""
from concurrent.futures import ThreadPoolExecutor
from .verify import read_log, verify
from pathlib import Path
from tempfile import TemporaryDirectory

from env.container import BridgeContainer


def compare(original, replayed, key, replay_key=None):
    left, right = verify(original, key), verify(replayed, replay_key or key)
    if not left["valid"] or not right["valid"]:
        raise ValueError("REPLAY-DIFF: invalid log")
    for field in ("scenario", "seed", "scenario_sha256", "tick", "tick_budget",
                  "exe_sha256", "ucp3_version", "module_sha256", "save_sha256"):
        if left["start"].get(field) != right["start"].get(field):
            raise ValueError(f"REPLAY-DIFF: start {field}")
    a, b = left["slices"], right["slices"]
    if not a or len(a) != len(b):
        raise ValueError("REPLAY-DIFF: slice count")
    for x, y in zip(a, b):
        for field in ("fingerprint", "tick", "ticks_run", "match_over"):
            if x.get(field) != y.get(field):
                raise ValueError(f"REPLAY-DIFF: slice {x['slice']} {field}")
    if left["outcome"] != right["outcome"]:
        raise ValueError("REPLAY-DIFF: outcome")
    return "REPLAY-SAME"


def replay(original, players, key):
    """Submit logged inputs to fresh players, resolving each end-turn concurrently."""
    if isinstance(original, (str, Path)):
        original = read_log(original)
    audit = verify(original, key)
    if not audit["valid"] or not audit["slices"]:
        raise ValueError("invalid or empty replay log")
    if any(e.get("kind") == "timeout" for e in original):
        raise ValueError("cannot replay timed-out turns")
    scenario = audit["start"]["scenario"]
    ai = scenario.get("mvm", scenario).get("ai_seat")
    active = {1, 2} - ({ai} if ai in (1, 2) else set())
    for slice_entry in audit["slices"]:
        inputs = [e for e in original if e.get("kind") == "input" and e.get("slice") == slice_entry["slice"]]
        ends = {}
        for entry in inputs:
            player, cmd, args = entry.get("player"), entry.get("cmd"), entry.get("args")
            if player not in active or not isinstance(cmd, str) or not isinstance(args, dict) or player in ends:
                raise ValueError("malformed or out-of-order input")
            if cmd == "end_turn":
                ends[player] = args
            else:
                # Referee writes a submission immediately after its input, under the lock.
                index = entry["seq"]
                following = original[index + 1] if index + 1 < len(original) else {}
                refused = (following.get("kind") == "submission" and
                           following.get("player") == player and
                           following.get("cmd") == cmd and following.get("ok") is False)
                try:
                    players[player]._call(cmd, **args)
                except Exception:
                    if not refused:
                        raise
                else:
                    if refused:
                        raise ValueError("REPLAY-DIFF: expected refusal")
        if set(ends) != active:
            raise ValueError("missing end_turn")
        with ThreadPoolExecutor(max_workers=len(active)) as pool:
            futures = [pool.submit(players[p]._call, "end_turn", **ends[p]) if hasattr(players[p], "_call")
                       else pool.submit(players[p].end_turn, ends[p].get("max_ticks", scenario.get("mvm", scenario).get("slice_ticks", 200))) for p in sorted(active)]
            for future in futures:
                future.result()


def replay_verified(original, key, *, container_factory=None):
    """Replay a signed episode in a fresh container and compare its canonical log."""
    if isinstance(original, (str, Path)):
        original = read_log(original)
    audit = verify(original, key)
    if not audit["valid"] or not audit["slices"]:
        raise ValueError("invalid or empty replay log")
    start = audit["start"]
    scenario = start["scenario"]
    ai = scenario.get("mvm", scenario).get("ai_seat")
    active = {1, 2} - ({ai} if ai in (1, 2) else set())
    factory = container_factory or BridgeContainer
    with factory(start["scenario_name"], start["seed"]) as container:
        players = {}
        try:
            for seat in sorted(active):
                players[seat] = container.client(seat)
            replay(original, players, key)
        finally:
            for player in players.values():
                player.close()
        with TemporaryDirectory() as directory:
            container.logs(directory)
            paths = list(Path(directory).rglob("episode-*.jsonl"))
            if len(paths) != 1:
                raise ValueError("REPLAY-DIFF: expected exactly one canonical log")
            return compare(original, read_log(paths[0]), key, container.log_key)
