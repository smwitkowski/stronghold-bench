"""Offline, aggregate-only diagnostics for private league transcript JSONL files."""
import argparse
import json
import sys
from collections import Counter, defaultdict
from datetime import datetime, timezone

from bridge.commands import SPECS, coerce_tool_call
from bridge.memory import MAP_SIDE


_BUILDINGS = frozenset(SPECS["find_sites"]["properties"]["building"]["enum"])


def read_rows(paths):
    """A torn final line is missing evidence. Never echo untrusted input or errors."""
    for path in paths:
        with open(path, "rb") as stream:
            for line in stream:
                if line.strip():
                    try:
                        yield json.loads(line)
                    except (ValueError, RecursionError):
                        yield None


def _number(value, minimum=0):
    return type(value) is int and minimum <= value < 2**53


class Parser(argparse.ArgumentParser):
    """Usage errors print a fixed line: argparse would echo arguments, which can be private paths."""

    def error(self, message):
        self.exit(2, self.format_usage() + f"{self.prog}: error: invalid arguments\n")


def run_cli(report, name):
    """Print a JSON report. Input failures get a fixed message: a traceback would echo paths or contents."""
    try:
        text = json.dumps(report(), indent=2, sort_keys=True)
    except OSError:
        sys.exit(f"{name}: cannot read an input file")
    except (ValueError, RecursionError):  # includes JSON and Unicode decoding errors
        sys.exit(f"{name}: an input file is malformed or inconsistent")
    try:
        print(text)
    except OSError:
        sys.exit(f"{name}: cannot write the report")


def _sites_ok(sites):
    """Distinct on-map coordinate pairs only. Anything else cannot be a site list the bridge returned."""
    points = [(s.get("x"), s.get("y")) if isinstance(s, dict) else None for s in sites]
    return (all(p and all(type(v) is int and 0 <= v < MAP_SIDE for v in p) for p in points)
            and len(set(points)) == len(points))


def _start(row):
    try:
        ts = datetime.fromisoformat(row.get("ts"))
        if ts.tzinfo is not None:
            delta = ts - datetime(1970, 1, 1, tzinfo=timezone.utc)
            return (delta.days * 86400 + delta.seconds) * 1_000_000 + delta.microseconds
    except (ValueError, TypeError, OverflowError):
        pass
    return None


def _name(call):
    fn = call.get("function") if isinstance(call, dict) else None
    name = fn.get("name") if isinstance(fn, dict) else None
    return name if isinstance(name, str) and (name in SPECS or name == "note") else "unknown"


def _batch(calls):
    if not isinstance(calls, list):
        return "unknown"
    names = {_name(call) for call in calls}
    if "find_sites" in names:
        return "find_sites"
    if "unknown" in names:
        return "unknown"
    if names - {"note", "end_turn"}:
        return "other"
    return "local" if names else "empty"


def _site_outcome(call, receipt):
    """Classify only linked replies. A short list does not measure probe count."""
    try:
        args = json.loads(call["function"].get("arguments"))
    except (TypeError, ValueError, RecursionError):
        return "unknown", "unknown"
    if not isinstance(args, dict):
        return "unknown", "unknown"
    building = args.get("building")
    if not isinstance(building, str) or building not in _BUILDINGS:
        building = "unknown"
    if (not isinstance(call.get("id"), str) or not call["id"] or not isinstance(receipt, dict)
            or receipt.get("tool_call_id") != call["id"]):
        return building, "unknown"
    result = receipt.get("result")
    if not isinstance(result, dict):
        return building, "unknown"
    if "error" in result:
        if (building != "unknown" and result.get("status") == 400
                and result["error"] == f"cannot build {building}: this mission's build menu does not offer it"):
            return building, "menu_hidden"
        return building, "error"
    _, args = coerce_tool_call("find_sites", args)
    limit, sites = args.get("limit", 5), result.get("result")
    if (type(limit) is not int or not 1 <= limit <= 50 or not isinstance(sites, list) or len(sites) > limit
            or not _sites_ok(sites)):
        return building, "unknown"
    if not sites:
        return building, "empty"
    return building, "short" if len(sites) < limit else "filled"


def _site_batch(row, replies):
    calls, results = row["tool_calls"], row.get("tool_results")
    results = results if isinstance(results, list) else []
    sites = [_site_outcome(call, results[i] if i < len(results) else None)
             for i, call in enumerate(calls) if _name(call) == "find_sites"]
    outcomes = set()
    for building, status in sites:
        replies[building][status] += 1
        outcomes.add({"empty": "short", "menu_hidden": "error"}.get(status, status))
    status = next(s for s in ("unknown", "error", "short", "filled") if s in outcomes)
    return status, sites[0] if len(calls) == 1 else None


def _spans(row, counts, tools):
    """Offsets and durations are independently rounded to milliseconds."""
    calls, results = row.get("tool_calls"), row.get("tool_results")
    calls = calls if isinstance(calls, list) else []
    results = results if isinstance(results, list) else []
    if len(results) < len(calls):
        counts["partial_results"] += 1
    spans = row.get("timing_spans")
    if spans is None:
        counts["missing_spans"] += 1
        return []
    if not isinstance(spans, list) or not spans:
        counts["invalid_span_rows"] += 1
        return []
    valid = []
    measured_calls = set()
    last_end, last_call = 0, -1
    for span in spans:
        if not isinstance(span, dict):
            counts["invalid_spans"] += 1
            continue
        phase = span.get("phase")
        offset, duration = span.get("offset_ms"), span.get("duration_ms")
        if (phase not in ("model", "backoff", "tool") or not _number(offset)
                or not _number(duration) or offset < last_end - 1):
            counts["invalid_spans"] += 1
            continue
        end = offset + duration
        elapsed = row.get("elapsed_ms")
        if phase == "tool":
            i = span.get("call_index")
            if (not _number(i) or i <= last_call or i >= len(calls)
                    or (_number(elapsed) and offset < elapsed - 1)):
                counts["invalid_spans"] += 1
                continue
            name = _name(calls[i])
            receipt = results[i] if i < len(results) else None
            result = receipt.get("result") if isinstance(receipt, dict) else None
            # Notes, end_turn and parse refusals never reach the game. An absent result may be a partial dispatch.
            if name in ("note", "end_turn") or (isinstance(result, dict) and result.get("stage") == "parse"):
                counts["invalid_spans"] += 1
                continue
            last_call = i
            measured_calls.add(i)
            tools[name]["calls"] += 1
            tools[name]["ms"] += duration
            if i >= len(results) or not isinstance(results[i], dict) or "result" not in results[i]:
                tools[name]["missing_results"] += 1
        elif last_call >= 0 or (_number(elapsed) and end > elapsed + 1):
            counts["invalid_spans"] += 1
            continue
        last_end = end
        valid.append((phase, offset * 1000, end * 1000))
    if not any(phase == "model" for phase, _, _ in valid):
        counts["missing_model_span"] += 1
    for i, (call, receipt) in enumerate(zip(calls, results)):
        result = receipt.get("result") if isinstance(receipt, dict) else None
        if (i not in measured_calls and _name(call) not in ("unknown", "note", "end_turn")
                and isinstance(result, dict) and result.get("stage") != "parse"):
            counts["rpc_results_without_spans"] += 1
    return valid


def _merge(intervals):
    merged = []
    for a, b in sorted(intervals):
        # A request rounded to 0 ms can separate two distinct, touching gaps.
        if merged and a < merged[-1][1]:
            merged[-1] = (merged[-1][0], max(b, merged[-1][1]))
        elif b > a:
            merged.append((a, b))
    return merged


def _intersection(left, right):
    """Both lists are sorted and disjoint."""
    j = 0
    for a, b in left:
        while j < len(right) and right[j][1] <= a:
            j += 1
        k = j
        while k < len(right) and right[k][0] < b:
            x, y = right[k]
            yield min(b, y) - max(a, x)
            k += 1


def _windows(rounds, counts, batches, site_batches, solo_sites):
    windows = defaultdict(list)
    local = defaultdict(Counter)
    long_batches = []
    previous = 0
    for number, (start, elapsed, spans, batch, sites) in sorted(rounds.items()):
        counts["missing_rounds"] += number - previous - 1
        previous = number
        if start is None:
            continue
        following = rounds.get(number + 1)
        stop = following[0] if following else None
        for phase, a, b in spans:
            if stop is not None and start + b > stop + 1000:
                counts["span_clock_conflicts"] += 1
                continue
            windows[phase].append((start + a, start + b))
        if not _number(elapsed):
            continue
        end = start + elapsed * 1000
        if stop is not None and stop < end - 1000:
            counts["clock_conflicts"] += 1
            continue
        windows["request"].append((start, end))
        if stop is None:
            continue
        stop = max(end, stop)
        windows["gap"].append((end, stop))
        counts["gaps"] += 1
        local[batch]["gaps"] += 1
        local[batch]["gap_us"] += stop - end
        long = stop - end > 10_000_000
        if sites:
            status, single = sites
            site_batches[status]["gaps"] += 1
            site_batches[status]["long_gaps"] += long
            if single:
                building, reply = single
                solo_sites[building][reply]["gaps"] += 1
                solo_sites[building][reply]["long_gaps"] += long
        if long:
            long_batches.append((end, stop, batch))
            windows["long_gap"].append((end, stop))
            local[batch]["long_gaps"] += 1
            counts["long_gaps"] += 1
        if any(phase == "tool" and start + b <= stop + 1000 for phase, _, b in spans):
            covered = _merge((max(end, start + a), min(stop, start + b))
                             for phase, a, b in spans if phase == "tool" and start + b <= stop + 1000)
            local[batch]["gaps_with_tool_spans"] += 1
            local[batch]["observed_tool_us"] += sum(b - a for a, b in covered)
    for name, values in local.items():
        batches[name].update(values)
    if "find_sites" in local and "other" in local:
        counts["mixed_seat_turns"] += 1
        for name in ("find_sites", "other"):
            batches["mixed_" + name].update(local[name])
    return {phase: _merge(items) for phase, items in windows.items()}, long_batches


def analyze(rows):
    """Group by match, turn and seat. Do not infer time for absent requests."""
    counts, phases, overlap = Counter(), Counter(), Counter()
    tools, batches = defaultdict(Counter), defaultdict(Counter)
    site_batches = defaultdict(Counter)
    solo_sites = defaultdict(lambda: defaultdict(Counter))
    site_replies = defaultdict(lambda: defaultdict(Counter))
    turns = defaultdict(lambda: defaultdict(dict))
    for row in rows:
        counts["rows"] += 1
        if not isinstance(row, dict):
            counts["invalid_rows"] += 1
            continue
        match, player = row.get("match_id"), row.get("player")
        turn, number = row.get("turn"), row.get("round")
        keyed = (isinstance(match, str) and bool(match) and type(player) is int and player in (1, 2)
                 and _number(turn, 1) and _number(number, 1))
        if keyed:
            rounds = turns[match, turn][player]
            if number in rounds:
                counts["duplicate_rounds"] += 1
                continue
        else:
            counts["unkeyed_rows"] += 1
        spans = _spans(row, counts, tools)
        for phase, a, b in spans:
            phases[phase + "_count"] += 1
            phases[phase + "_ms"] += (b - a) // 1000
        start, elapsed = _start(row), row.get("elapsed_ms")
        if start is None:
            counts["missing_timestamp"] += 1
        if not _number(elapsed):
            counts["missing_elapsed"] += 1
        batch = _batch(row.get("tool_calls"))
        sites = None
        if batch == "find_sites":
            counts["site_batches"] += 1
            counts["site_calls"] += sum(_name(call) == "find_sites" for call in row["tool_calls"])
            seat_key = f"p{player}" if type(player) is int and player in (1, 2) else "unknown"
            sites = _site_batch(row, site_replies[seat_key])
        if keyed:
            rounds[number] = start, elapsed, spans, batch, sites

    for seats in turns.values():
        counts["seat_turns"] += len(seats)
        counts["paired_turns"] += len(seats) == 2
        windows = {p: _windows(rounds, counts, batches, site_batches, solo_sites) for p, rounds in seats.items()}
        for player, (seat, long_batches) in windows.items():
            peer, peer_batches = windows.get(3 - player, ({}, []))
            for phase, intervals in seat.items():
                duration = sum(b - a for a, b in intervals)
                overlap[phase + "_seat"] += duration
                overlap[phase + "_union"] += duration
                if player == 1 and phase in peer:
                    shared = sum(_intersection(intervals, peer.get(phase, [])))
                    overlap[phase + "_union"] -= shared
                    overlap[phase + "_simultaneous"] += shared
            for a, b in (("long_gap", "request"), ("long_gap", "gap"), ("tool", "model")):
                if a in seat and b in peer:
                    overlap[a + "_peer_" + b] += sum(_intersection(seat[a], peer[b]))
            for start, end, batch in long_batches:
                shared = {name for a, b, name in peer_batches if start < b and a < end}
                if shared:
                    counts["long_gaps_with_peer_long_gap"] += 1
                if "find_sites" in shared:
                    batches[batch]["long_gaps_overlapping_peer_long_site_gap"] += 1
    if counts["site_batches"]:
        # Last rounds and incomplete transcripts have no usable next-start boundary.
        counts["site_batches_without_gap"] = counts["site_batches"] - batches.get("find_sites", {}).get("gaps", 0)
    for batch in batches.values():
        for key in ("gap", "observed_tool"):
            if key + "_us" in batch:
                batch[key + "_ms"] = batch.pop(key + "_us") / 1000
    solo_totals = defaultdict(Counter)
    for building, replies in solo_sites.items():
        for values in replies.values():
            solo_totals[building].update(values)
    return {"coverage": dict(counts), "spans": dict(phases), "tools": dict(tools),
            "site_replies": {seat: dict(values) for seat, values in site_replies.items()},
            "site_batches": dict(site_batches), "single_site_calls": dict(solo_totals),
            "single_site_by_reply": {building: dict(values) for building, values in solo_sites.items()},
            "batches": dict(batches), "windows_ms": {k: v / 1000 for k, v in overlap.items()}}


def main(argv=None):
    parser = Parser(prog="python3 -m eval.trace_timing", description=__doc__)
    parser.add_argument("files", nargs="+", help="One run's seat transcripts, with unique match IDs")
    files = parser.parse_args(argv).files
    run_cli(lambda: analyze(read_rows(files)), "trace_timing")


if __name__ == "__main__":
    main()
