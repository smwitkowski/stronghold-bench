"""Strict replay of the referee's signed input stream."""
import re
from concurrent.futures import ThreadPoolExecutor
from .verify import read_log, verify
from pathlib import Path
from tempfile import TemporaryDirectory

from bridge.referee import ADMISSIONS, FLUSH_ORDERS
from env.container import BridgeContainer

# The referee's protocol rules, stamped in every start record and reported by /health. A record or reply without one
# predates it and ran under "arrival".
RULES = {"flush_order": FLUSH_ORDERS, "admission": ADMISSIONS}


def protocol(record):
    """{rule: value} for a start record or bridge health reply, "arrival" for each rule it predates."""
    rules = {}
    for name, allowed in RULES.items():
        rules[name] = record.get(name, "arrival")
        if rules[name] not in allowed:
            raise ValueError(f"REPLAY-DIFF: unknown {name} {rules[name]!r}")
    return rules


def check_bridge_protocol(player, start):
    """Refuse playback before any input when the bridge would run under another rule than the log was played under
    (an older image ignores BENCH_FLUSH_ORDER / BENCH_ADMISSION and has no such field in its health reply, so it
    counts as arrival)."""
    health = player.health()
    if not isinstance(health, dict) or health.get("ok") is not True:
        raise ValueError(f"REPLAY-DIFF: bridge health {health!r}")
    bridge, log = protocol(health), protocol(start)
    for name in RULES:
        if bridge[name] != log[name]:
            raise ValueError(f"REPLAY-DIFF: bridge {name} {bridge[name]!r}, log {log[name]!r}")


UNAUTHENTICATED = "REPLAY-SAME (unauthenticated original)"
_MAC = re.compile(r"[0-9a-f]{64}")


def unauthenticated(entries):
    """verify() for a log whose key is lost (a run with a throwaway key): its chain, pins, records and MAC shapes are
    checked, its MACs cannot be. The result says authenticated: False. Never a substitute for verify where the key
    exists."""
    audit = verify(entries, b"")
    errors = [e for e in audit["errors"] if not e.startswith("invalid MAC")]
    errors += [f"malformed MAC at entry {i}" for i, e in enumerate(entries) if not _MAC.fullmatch(str(e.get("mac")))]
    return {**audit, "errors": errors, "valid": not errors, "authenticated": False}


def compare(original, replayed, key, replay_key=None):
    """REPLAY-SAME when the replayed log matches the original's pins, slices and outcome. key=None: the original cannot
    be authenticated (see unauthenticated), so the replayed log's own key is required and a match is reported as
    UNAUTHENTICATED, never as plain REPLAY-SAME."""
    if key is None:
        if not replay_key:
            raise ValueError("compare without the original's key needs the replayed log's key (replay_key)")
        left = unauthenticated(original)
    else:
        left = verify(original, key)
    right = verify(replayed, replay_key or key)
    if not left["valid"] or not right["valid"]:
        raise ValueError("REPLAY-DIFF: invalid log")
    a, b = protocol(left["start"]), protocol(right["start"])
    for name in RULES:
        if a[name] != b[name]:
            raise ValueError(f"REPLAY-DIFF: start {name}")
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
    return "REPLAY-SAME" if key is not None else UNAUTHENTICATED


def _legacy_point_refusal(cmd, submission):
    # Before this read existed, the parser rejected it. Its new success has no game effects.
    return (cmd == "nearest_legal_point" and submission.get("stage") == "parse"
            and submission.get("error") == "unknown command: nearest_legal_point")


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
    for seat in sorted(active):
        check_bridge_protocol(players[seat], audit["start"])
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
                    if refused and not _legacy_point_refusal(cmd, following):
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
    with factory(start["scenario_name"], start["seed"], **protocol(start)) as container:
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


def _episode(original, key):
    entries = read_log(original) if isinstance(original, (str, Path)) else original
    if key is not None:
        audit = verify(entries, key)
        if not audit["valid"]:
            raise ValueError("invalid replay log: " + "; ".join(audit["errors"]))
        start, slices = audit["start"], audit["slices"]
    else:
        starts = [e for e in entries if e.get("kind") == "start"]
        if len(starts) != 1:
            raise ValueError("expected one start record")
        start = starts[0]
        slices = [e for e in entries if e.get("kind") == "slice"]
    if not slices or any(e.get("kind") == "timeout" for e in entries):
        raise ValueError("empty or timed-out replay")
    return entries, start, slices


_READ_ONLY_CMDS = frozenset({"state", "events", "report", "building_info", "ascii_map", "find_sites", "nearest_legal_point", "look", "commands", "health"})


def _off_map_look(cmd, args, error):
    # Decided by the coordinates and the map alone, before the camera moves: the match refused it too, unlogged.
    return cmd == "look" and str(error) == f"({args.get('x')},{args.get('y')}) is off the map"


def _submit_slice(entries, number, players, skip=frozenset(), tolerated=_READ_ONLY_CMDS):
    """Replay one logged slice's inputs (all but the commands in skip) and return {seat: end_turn args} in the order
    the log has them. Refusals must match the log, except that a tolerated command, or a look at a point off the map,
    may fail where the log shows none."""
    ends = {}
    for index, entry in enumerate(entries):
        if entry.get("kind") != "input" or entry.get("slice") != number:
            continue
        player, cmd, args = entry.get("player"), entry.get("cmd"), entry.get("args")
        if player not in players or not isinstance(cmd, str) or not isinstance(args, dict) or player in ends:
            raise ValueError("malformed or out-of-order input")
        if cmd == "end_turn":
            ends[player] = args
            continue
        if cmd in skip:
            continue
        following = entries[index + 1] if index + 1 < len(entries) else {}
        refused = following.get("kind") == "submission" and following.get("player") == player and following.get("cmd") == cmd and following.get("ok") is False
        try:
            players[player]._call(cmd, **args)
        except Exception as error:
            if not refused and cmd not in tolerated and not _off_map_look(cmd, args, error):
                raise
        else:
            if refused and not _legacy_point_refusal(cmd, following):
                raise ValueError("REPLAY-DIFF: expected refusal")
    if set(ends) != set(players):
        raise ValueError("missing end_turn")
    return ends


def _play_slices(entries, start, slices, container, callback):
    scenario = start["scenario"]
    ai = scenario.get("mvm", scenario).get("ai_seat")
    active = sorted({1, 2} - ({ai} if ai in (1, 2) else set()))
    players = {}
    try:
        for seat in active:
            players[seat] = container.client(seat)
        check_bridge_protocol(players[active[0]], start)
        for slice_entry in slices:
            ends = _submit_slice(entries, slice_entry["slice"], players)
            with ThreadPoolExecutor(max_workers=len(active)) as pool:
                futures = {p: pool.submit(players[p]._call, "end_turn", **ends[p]) for p in active}
                responses = {p: future.result() for p, future in futures.items()}
            if any(isinstance(r, dict) and r.get("match_over") for r in responses.values()):
                states = {p: (responses[p].get("state") if isinstance(responses[p], dict) else None) or {} for p in active}
            else:
                states = {p: players[p].state() for p in active}
            callback(slice_entry, states)
    finally:
        for player in players.values():
            player.close()


def replay_watch(original, *, key=None, vnc_port=5900, slice_delay=0.0, start_slice=0, speed=60, container_factory=None, on_slice=None):
    """Watch a replay over VNC; without a key the log is not authenticated."""
    import time
    if start_slice < 0 or slice_delay < 0:
        raise ValueError("start_slice and slice_delay must be non-negative")
    entries, start, slices = _episode(original, key)
    factory = container_factory or BridgeContainer
    kwargs = {"vnc": True, "vnc_port": vnc_port, **protocol(start)}
    if factory is BridgeContainer:
        kwargs["speed"] = speed
    with factory(start["scenario_name"], start["seed"], **kwargs) as container:
        def observe(entry, states):
            if entry["slice"] >= start_slice:
                if on_slice is not None:
                    on_slice(entry, states)
                if slice_delay:
                    time.sleep(slice_delay)
        _play_slices(entries, start, slices, container, observe)


def main():
    import argparse
    parser = argparse.ArgumentParser(description="Watch a recorded game over VNC")
    parser.add_argument("--watch", required=True, metavar="EPISODE")
    parser.add_argument("--key", help="HMAC key used by the referee")
    parser.add_argument("--vnc-port", type=int, default=5900)
    parser.add_argument("--slice-delay", type=float, default=0.0)
    parser.add_argument("--speed", type=int, default=60)
    parser.add_argument("--start-slice", type=int, default=0)
    args = parser.parse_args()
    print(f"VNC: vnc://127.0.0.1:{args.vnc_port}", flush=True)
    replay_watch(args.watch, key=args.key, vnc_port=args.vnc_port, slice_delay=args.slice_delay, start_slice=args.start_slice, speed=args.speed)


if __name__ == "__main__":
    main()
