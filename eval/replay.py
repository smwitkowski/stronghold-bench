"""Replay canonical referee JSONL in slice order.

compare checks two signed logs offline. replay uses caller-owned clients and
replay_verified creates a container, replays and compares the resulting log.
Run python -m eval.replay --watch EPISODE for VNC playback. Without --key,
watch mode trusts the file. Only watch and frame capture tolerate failed reads.
"""
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing, contextmanager, nullcontext
from pathlib import Path
from tempfile import TemporaryDirectory

from env.container import BridgeContainer

from .verify import _iter_log, _verify_rows, read_log, verify


def compare(original, replayed, key, replay_key=None):
    return _compare_audits(verify(original, key), verify(replayed, replay_key or key))


def _compare_audits(left, right):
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


def _replay_file(path, key, *, watch=False):
    """Keep playback rows, auditing the entire file except for unkeyed watch."""
    entries = []

    def capture(rows):
        after_input = False
        for entry in rows:
            kind = entry.get("kind")
            # Never make a later refusal appear adjacent by dropping intervening events.
            if kind in ("input", "timeout") or (after_input and kind == "submission"):
                entries.append(entry)
            after_input = kind == "input"
            yield entry

    with closing(_iter_log(path)) as rows:
        if watch and key is None:
            # Without an audit the viewer needs the original start and slice rows.
            for entry in capture(rows):
                if entry.get("kind") in ("start", "slice"):
                    entries.append(entry)
            return entries, None
        audit = _verify_rows(capture(rows), key)
    return entries, audit


def _prepare_replay(original, key):
    if isinstance(original, (str, Path)):
        original, audit = _replay_file(original, key)
    else:
        audit = verify(original, key)
    if not audit["valid"] or not audit["slices"]:
        raise ValueError("invalid or empty replay log")
    return original, audit


def replay(original, players, key):
    """Submit logged inputs to fresh players, resolving PvP end-turns concurrently."""
    entries, audit = _prepare_replay(original, key)
    _play_audited(entries, players, audit)


def _turn_pool(active):
    # Only PvP needs simultaneous submissions to unblock the referee.
    return ThreadPoolExecutor(max_workers=len(active)) if len(active) > 1 else nullcontext()


def _play_audited(original, players, audit):
    if any(e.get("kind") == "timeout" for e in original):
        raise ValueError("cannot replay timed-out turns")
    start = audit["start"]
    active = _active_seats(start)
    with _turn_pool(active) as pool:
        for _, indices in _slice_inputs(original, audit["slices"]):
            _play_turn(original, indices, players, active, start["scenario"], pool=pool, watch=False)


@contextmanager
def _replay_clients(container, active):
    players = {}
    try:
        for seat in active:
            players[seat] = container.client(seat)
        yield players
    finally:
        # Attempt every close in seat order, but still surface the first failure.
        first_error = None
        for player in players.values():
            try:
                player.close()
            except Exception as exc:
                if first_error is None:
                    first_error = exc
        if first_error is not None:
            raise first_error


def replay_verified(original, key, *, container_factory=None):
    """Replay a signed episode in a fresh container and compare its canonical log."""
    # Files yield a private snapshot. Caller-owned rows can change in container
    # callbacks and must still be verified again before playback and comparison.
    from_file = isinstance(original, (str, Path))
    entries, audit = _prepare_replay(original, key)
    start = audit["start"]
    active = _active_seats(start)
    factory = container_factory or BridgeContainer
    with factory(start["scenario_name"], start["seed"]) as container:
        with _replay_clients(container, active) as players:
            if from_file:
                _play_audited(entries, players, audit)
            else:
                replay(original, players, key)
        with TemporaryDirectory() as directory:
            container.logs(directory)
            paths = list(Path(directory).rglob("episode-*.jsonl"))
            if len(paths) != 1:
                raise ValueError("REPLAY-DIFF: expected exactly one canonical log")
            if from_file:
                return _compare_audits(audit, verify(paths[0], container.log_key or key))
            return compare(original, paths[0], key, container.log_key)


def _episode(original, key, *, playback_only=False):
    from_file = isinstance(original, (str, Path))
    if from_file and playback_only:
        entries, audit = _replay_file(original, key, watch=True)
    else:
        # Frame capture needs the full event history for its timeline.
        entries = read_log(original) if from_file else original
        audit = verify(entries, key) if key is not None else None
    if audit is not None:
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


_READ_ONLY_CMDS = frozenset({"state", "events", "report", "building_info", "ascii_map", "find_sites", "look", "commands", "health"})


def _active_seats(start: dict) -> list[int]:
    scenario = start["scenario"]
    ai = scenario.get("mvm", scenario).get("ai_seat")
    return [seat for seat in (1, 2) if seat != ai]


def _submit_input(client, entry, following, *, watch: bool) -> None:
    # Only the immediately following submission can record this input's refusal.
    cmd = entry["cmd"]
    refused = (
        following.get("kind") == "submission"
        and following.get("player") == entry["player"]
        and following.get("cmd") == cmd
        and following.get("ok") is False
    )
    try:
        client._call(cmd, **entry["args"])
    except Exception:
        if not refused and not (watch and cmd in _READ_ONLY_CMDS):
            raise
    else:
        if refused:
            raise ValueError("REPLAY-DIFF: expected refusal")


def _slice_inputs(entries, slices):
    """Index once, preserving input order and adjacency to submission records."""
    inputs = defaultdict(list)
    unindexed = []
    for index, entry in enumerate(entries):
        if entry.get("kind") == "input":
            number = entry.get("slice")
            if isinstance(number, (list, dict)):
                # Noncanonical JSON values still support the viewer's equality check.
                unindexed.append((number, index))
            else:
                inputs[number].append(index)

    for slice_entry in slices:
        number = slice_entry["slice"]
        if isinstance(number, (list, dict)):
            yield slice_entry, [i for value, i in unindexed if value == number]
        else:
            yield slice_entry, inputs[number]


def _play_turn(entries, indices, players, active, scenario, *, pool: ThreadPoolExecutor | None, watch: bool) -> dict:
    """Submit each seat's commands before resolving end_turn for all active seats."""
    ends = {}
    for index in indices:
        entry = entries[index]
        player, cmd, args = entry.get("player"), entry.get("cmd"), entry.get("args")
        if player not in active or not isinstance(cmd, str) or not isinstance(args, dict) or player in ends:
            raise ValueError("malformed or out-of-order input")
        if cmd == "end_turn":
            ends[player] = args
        else:
            following = entries[index + 1] if index + 1 < len(entries) else {}
            _submit_input(players[player], entry, following, watch=watch)
    if set(ends) != set(active):
        raise ValueError("missing end_turn")

    futures = {}
    for seat in active:
        client = players[seat]
        if watch or hasattr(client, "_call"):
            submit, arg, kwargs = client._call, "end_turn", ends[seat]
        else:
            ticks = scenario.get("mvm", scenario).get("slice_ticks", 200)
            submit, arg, kwargs = client.end_turn, ends[seat].get("max_ticks", ticks), {}
        if pool is None:
            return {seat: submit(arg, **kwargs)}
        futures[seat] = pool.submit(submit, arg, **kwargs)
    return {seat: future.result() for seat, future in futures.items()}


def _play_slices(entries, start, slices, container, callback):
    active = _active_seats(start)
    with _replay_clients(container, active) as players:
        with _turn_pool(active) as pool:
            for slice_entry, indices in _slice_inputs(entries, slices):
                responses = _play_turn(entries, indices, players, active, start["scenario"], pool=pool, watch=True)
                if any(isinstance(r, dict) and r.get("match_over") for r in responses.values()):
                    states = {p: (responses[p].get("state") if isinstance(responses[p], dict) else None) or {} for p in active}
                else:
                    states = {p: players[p].state() for p in active}
                callback(slice_entry, states)


def replay_watch(original, *, key=None, vnc_port=5900, slice_delay=0.0, start_slice=0, speed=60, container_factory=None, on_slice=None):
    """Watch a replay over VNC; without a key the log is not authenticated."""
    import time
    if start_slice < 0 or slice_delay < 0:
        raise ValueError("start_slice and slice_delay must be non-negative")
    entries, start, slices = _episode(original, key, playback_only=True)
    factory = container_factory or BridgeContainer
    kwargs = {"vnc": True, "vnc_port": vnc_port}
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
