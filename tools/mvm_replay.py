"""Replay and compare signed referee logs without exposing player-private data."""
import hashlib
import hmac
import json
from concurrent.futures import ThreadPoolExecutor


def verify(entries, key):
    """Verify sequence, linkage and every MAC; key is bytes."""
    previous = ""
    if not entries:
        raise ValueError("empty match log")
    for seq, entry in enumerate(entries):
        payload = dict(entry)
        mac = payload.pop("mac", None)
        if payload.get("seq") != seq or payload.get("prev") != previous or not isinstance(mac, str):
            raise ValueError(f"broken chain at entry {seq}")
        expected = hmac.new(key, json.dumps(payload, sort_keys=True).encode(), hashlib.sha256).hexdigest()
        if not hmac.compare_digest(mac, expected):
            raise ValueError(f"invalid MAC at entry {seq}")
        previous = mac
    return True


def slices(entries):
    result = [e for e in entries if e.get("kind") == "slice"]
    if not result:
        raise ValueError("log has no completed slices")
    for index, entry in enumerate(result):
        if entry.get("slice") != index or not entry.get("fingerprint") or "match_over" not in entry:
            raise ValueError(f"slice {index} lacks fingerprint, match result, or contiguous index")
    if not result[-1]["match_over"]:
        raise ValueError("log does not contain a completed match")
    return result


def compare(original, replayed, key, *, refusal_wording=False):
    """Verify and compare logs; tolerant mode returns refusal wording differences."""
    verify(original, key)
    verify(replayed, key)
    left, right = slices(original), slices(replayed)
    if len(left) != len(right):
        raise ValueError("slice count differs")
    for a, b in zip(left, right):
        for field in ("fingerprint", "ticks_run", "match_over"):
            if a[field] != b[field]:
                raise ValueError(f"slice {a['slice']} differs: {field}")
    def commands(entries):
        fields = ("slice", "player", "cmd", "args", "result", "queue_order")
        return [tuple(e.get(field) for field in fields) for e in entries if e.get("kind") == "command"]
    original_commands, replayed_commands = commands(original), commands(replayed)
    differences = []
    if len(original_commands) != len(replayed_commands):
        raise ValueError("executed commands or results differ")
    for a, b in zip(original_commands, replayed_commands):
        if a == b:
            continue
        left_result, right_result = a[4], b[4]
        if (refusal_wording and a[:4] == b[:4] and a[5] == b[5]
                and isinstance(left_result, dict) and isinstance(right_result, dict)
                and left_result.get("ok") is False and right_result.get("ok") is False
                and isinstance(left_result.get("error"), str) and isinstance(right_result.get("error"), str)
                and {k: v for k, v in left_result.items() if k != "error"}
                == {k: v for k, v in right_result.items() if k != "error"}):
            differences.append((a[0], a[1], a[2], left_result["error"], right_result["error"]))
        else:
            raise ValueError("executed commands or results differ")
    return differences if refusal_wording else True


def replay(original, players, key):
    """Verify and replay a signed, complete sequence of accepted player inputs.

    The referee must log each accepted input at submission time as kind
    ``input``, including look and end_turn, in global order. Execution-time
    command records cannot reconstruct camera/command interleaving.
    """
    verify(original, key)
    completed = slices(original)
    starts = [e for e in original if e.get("kind") == "mvm_start"]
    if len(starts) != 1 or starts[0].get("input_history_complete") is not True:
        raise ValueError("replay unavailable: signed log lacks complete input history")
    if any(e.get("kind") == "timeout" for e in original):
        raise ValueError("replay of timed-out turns is not supported")
    for slice_entry in completed:
        n = slice_entry["slice"]
        inputs = [e for e in original if e.get("kind") == "input" and e.get("slice") == n]
        ends = {}
        for entry in inputs:
            player, cmd, args = entry.get("player"), entry.get("cmd"), entry.get("args")
            if player not in (1, 2) or not isinstance(cmd, str) or not isinstance(args, dict):
                raise ValueError(f"slice {n} has malformed input")
            if player in ends:
                raise ValueError(f"slice {n} has input after end_turn")
            if cmd == "end_turn":
                if set(args) != {"max_ticks"}:
                    raise ValueError(f"slice {n} lacks end-turn length")
                ends[player] = args["max_ticks"]
            else:
                players[player]._call(cmd, **args)
        if set(ends) != {1, 2}:
            raise ValueError(f"slice {n} lacks both end-turn inputs")
        with ThreadPoolExecutor(max_workers=2) as executor:
            calls = [executor.submit(players[p].end_turn, ends[p]) for p in (1, 2)]
            for call in calls:
                call.result()
