"""Correlate one private episode's server records and LLM tool spans. No key or game access."""
from collections import Counter, defaultdict
from hashlib import sha256
import json
import re

from bridge.commands import coerce_tool_call
from .trace_timing import _intersection, _merge, _name, _number, _spans, Parser, read_rows, run_cli


_MARKS = ("arrived_ns", "dispatched_ns", "worker_ns", "waiting_ns", "acquired_ns", "returned_ns")
_ACK_FIELDS = ("probe_dispatch_ns", "probe_ack_ns", "probe_acks", "probe_ack_reads", "probe_first_read_acks")
_DETAIL_FIELDS = ("probes", "probe_ns", "enumeration_ns", "candidates") + _ACK_FIELDS


def _server_spans(records, inputs, counts):
    matches, seen = {}, set()
    for record in records:
        seq = record.get("input_seq") if isinstance(record, dict) else None
        if not _number(seq) or seq not in inputs:
            counts["unlinked_records"] += 1
            continue
        entry = inputs[seq]
        mac = entry.get("mac")
        if (not isinstance(mac, str) or not re.fullmatch("[0-9a-f]{64}", mac)
                or record.get("input_digest") != sha256(mac.encode()).hexdigest()):
            counts["unlinked_records"] += 1
            continue
        if seq in seen:
            matches.pop(seq, None)
            counts["duplicate_records"] += 1
            continue
        seen.add(seq)
        if not _valid_server(record, entry["cmd"]):
            counts["invalid_records"] += 1
            continue
        matches[seq] = record
    # Input order is fixed by the same condition that protects the whole search.
    # A worker can return later, after the next worker has acquired the condition.
    earliest = 0
    for seq in sorted(matches):
        record = matches[seq]
        if record["acquired_ns"] < earliest:
            raise ValueError("server clocks conflict with serialized referee inputs")
        earliest = record.get("search_started_ns", record["acquired_ns"]) + record.get("search_ns", 0)
    return matches


def _valid_server(record, cmd):
    marks = [record.get(k) for k in _MARKS]
    if not all(_number(t) for t in marks) or marks != sorted(marks):
        return False
    region = record.get("region_ns", 0)
    if not _number(region) or region > marks[-1] - marks[-2]:
        return False
    search_fields = ("search_started_ns",) + _DETAIL_FIELDS
    if cmd != "find_sites" and any(k in record for k in ("region_ns", "search_ns") + search_fields):
        return False
    if "search_ns" not in record:
        return not any(k in record for k in search_fields)
    start, duration = record.get("search_started_ns"), record["search_ns"]
    if not (_number(start) and _number(duration) and marks[-2] + region <= start and start + duration <= marks[-1]):
        return False
    if not any(k in record for k in _DETAIL_FIELDS):
        return True
    n, probe = record.get("probes"), record.get("probe_ns")
    if not (_number(n) and _number(probe) and probe <= duration and (n > 0 or probe == 0)):
        return False
    if any(k in record for k in _ACK_FIELDS):
        if not all(_number(record.get(k)) for k in _ACK_FIELDS):
            return False
        dispatch, ack, completed, reads, first = (record[k] for k in _ACK_FIELDS)
        if not (0 < completed <= n and first <= completed and dispatch + ack <= probe):
            return False
        # Each acknowledgement after the first poll took at least two reads.
        if reads < first + 2 * (completed - first) or (completed == first and reads != completed):
            return False
    if "enumeration_ns" not in record and "candidates" not in record:
        return True  # Older detailed captures measured probes only.
    candidates, elapsed = record.get("candidates"), record.get("enumeration_ns")
    return _number(candidates) and n <= candidates and _number(elapsed) and elapsed + probe <= duration


def _dispatches(rounds):
    """Strict, ordered reconstruction of the LLM runner's game calls within a seat-turn."""
    if sorted(r["round"] for r in rounds) != list(range(1, len(rounds) + 1)):
        return None
    dispatched = []
    for row in sorted(rounds, key=lambda r: r["round"]):
        calls, replies = row.get("tool_calls"), row.get("tool_results")
        if not isinstance(calls, list) or not isinstance(replies, list) or len(replies) > len(calls):
            return None
        checks = Counter()
        _spans(row, checks, defaultdict(Counter))
        if checks["invalid_spans"] or checks["invalid_span_rows"]:
            return None
        durations = {s["call_index"]: s["duration_ms"] for s in row.get("timing_spans") or []
                     if s["phase"] == "tool"}
        if durations and max(durations) >= len(calls):
            return None
        for i, call in enumerate(calls):
            name = _name(call)
            if i < len(replies):
                reply = replies[i]
                if (not isinstance(reply, dict) or not isinstance(call, dict)
                        or not isinstance(call.get("id"), str) or not call["id"]
                        or reply.get("tool_call_id") != call["id"] or not isinstance(reply.get("result"), dict)):
                    return None
                if reply["result"].get("stage") == "parse":
                    if i in durations:
                        return None
                    continue
            elif i not in durations:
                # A failed dispatch can leave an unattempted suffix. The exact input
                # count below must still agree. Never bridge a hole in the middle.
                if any(j > i for j in durations):
                    return None
                break
            if name in ("note", "end_turn"):
                continue
            if name == "unknown":
                return None
            try:
                args = json.loads(call["function"].get("arguments"))
                if not isinstance(args, dict):
                    return None
                name, args = coerce_tool_call(name, args)
                dispatched.append((name, json.dumps(args, sort_keys=True, allow_nan=False), durations.get(i)))
            except (TypeError, ValueError, RecursionError):
                return None
    return dispatched


def _align(rounds, inputs):
    # Automatic observation calls precede planning. A deadline can omit the final end_turn.
    if [r["cmd"] for r in inputs[:2]] != ["state", "events"]:
        return None
    planned = inputs[2:-1] if inputs[-1]["cmd"] == "end_turn" else inputs[2:]
    calls = _dispatches(rounds)
    if calls is None or len(calls) != len(planned):
        return None
    for (name, args, _), row in zip(calls, planned):
        try:
            if name != row["cmd"] or args != json.dumps(row.get("args"), sort_keys=True, allow_nan=False):
                return None
        except (TypeError, ValueError, RecursionError):
            return None
    return [(entry["seq"], duration) for entry, (_, _, duration) in zip(planned, calls)]


def analyze_episode(log, transcripts, records=()):
    """Aggregate only complete tool pairs. Never align clocks across processes."""
    counts, totals = Counter(), defaultdict(Counter)
    inputs, grouped, rounds = {}, defaultdict(list), defaultdict(list)
    index = -1
    for index, row in enumerate(log):
        if (not isinstance(row, dict) or type(row.get("seq")) is not int or row["seq"] != index
                or (row.get("kind") == "start") != (index == 0)):
            raise ValueError("expected one contiguous referee log")
        if row.get("kind") != "input":
            continue
        player, turn = row.get("player"), row.get("slice")
        if type(player) is not int or player not in (1, 2) or not _number(turn) or not isinstance(row.get("cmd"), str):
            raise ValueError("invalid referee input")
        grouped[player, turn].append(row)
        inputs[index] = row
    if index < 0:
        raise ValueError("empty referee log")
    spans = _server_spans(records, inputs, counts)
    match = None
    for row in transcripts:
        if not isinstance(row, dict):
            counts["invalid_rows"] += 1
            continue
        player, turn, key = row.get("player"), row.get("slice"), row.get("match_id")
        if (type(player) is not int or player not in (1, 2) or not _number(turn)
                or not _number(row.get("round"), 1) or not _number(row.get("turn"), 1)
                or row["turn"] != turn + 1 or not isinstance(key, str) or not key):
            counts["invalid_rows"] += 1
            continue
        if match is not None and key != match:
            raise ValueError("expected transcripts from one match")
        match = key
        rounds[player, turn].append(row)
    paired, searches = [], defaultdict(list)
    for key, rows in rounds.items():
        aligned = _align(rows, grouped[key])
        if aligned is None:
            counts["ambiguous_seat_turns"] += 1
            continue
        counts["aligned_seat_turns"] += 1
        for seq, duration in aligned:
            counts["aligned_calls"] += 1
            span = spans.get(seq)
            if duration is None:
                counts["missing_tool_spans"] += 1
            if span is None:
                counts["missing_server_spans"] += 1
            if span is None or duration is None:
                continue
            if span["returned_ns"] - span["arrived_ns"] > duration * 1_000_000 + 500_000:
                counts["duration_conflicts"] += 1
                continue
            paired.append((key, inputs[seq]["cmd"], duration, span))
            if "search_ns" in span:
                start = span["search_started_ns"]
                searches[key].append((start, start + span["search_ns"]))
    searches = {key: _merge(values) for key, values in searches.items()}
    for (player, turn), name, duration, span in paired:
        counts["paired_calls"] += 1
        out = totals[name]
        arrived, sent, worker, waiting, acquired, returned = [span[k] for k in _MARKS]
        out.update(calls=1, client_ms=duration, server_ns=returned - arrived, before_dispatch_ns=sent - arrived,
                   worker_queue_ns=worker - sent, before_condition_ns=waiting - worker,
                   condition_wait_ns=acquired - waiting, after_acquire_ns=returned - acquired)
        for field in ("region_ns", "search_ns") + _DETAIL_FIELDS:
            if field in span:
                out[field] += span[field]
        for field in ("region", "search", "probe", "enumeration", "probe_ack"):
            if field + "_ns" in span:
                out[field + "_samples"] += 1
        peer = searches.get((3 - player, turn))
        if peer:
            out["wait_during_peer_search_ns"] += sum(_intersection([(waiting, acquired)], peer))
    return {"coverage": dict(counts), "tools": {
        name: {k[:-3] + "_ms" if k.endswith("_ns") else k: v / 1_000_000 if k.endswith("_ns") else v
               for k, v in values.items()} for name, values in totals.items()}}


def main(argv=None):
    parser = Parser(prog="python3 -m eval.server_timing", description=__doc__)
    parser.add_argument("log")
    parser.add_argument("transcripts", nargs="+")
    parser.add_argument("--server", help="Private server JSONL for this episode, if recorded")
    args = parser.parse_args(argv)
    records = read_rows([args.server]) if args.server else ()
    run_cli(lambda: analyze_episode(read_rows([args.log]), read_rows(args.transcripts), records), "server_timing")


if __name__ == "__main__":
    main()
